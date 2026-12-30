"""Comandă `!github` (#111): acțiuni GitHub prin lanțul CLI configurat + agy."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Awaitable, Callable

from commands.dispatch import dispatch_message
from commands.registry import Command, CommandRegistry
from commands.task import (
    MAIN_ENV,
    RATE_LIMIT_MARKERS,
    TASK_TIMEOUT_SECONDS,
    CliLimitRegistry,
    build_task_prompt,
    extract_retry_after_seconds,
    find_cli,
    kill_on_timeout,
    load_task_chain,
    run_kilo,
    run_opencode,
    strip_ansi,
    task_env,
)
from providers.base import ProviderResponse
from security.redaction import SecretRegistry, friendly_error_message, redact_exception
from security.resource_guards import Cooldown, ResourceLimits

ROOT_DIR = Path(__file__).resolve().parent.parent
GITHUB_SUFFIX = " Execute directly without asking for confirmation."

GithubProvider = Callable[..., Awaitable[ProviderResponse]]


def github_chain(main_env: Path = MAIN_ENV) -> tuple[str, ...]:
    """Providerii din `TASK_PROVIDERS` (#110) + `agy` ca fallback final (#106, #109, #224)."""
    return tuple(dict.fromkeys(load_task_chain(main_env) + ("agy",)))


async def run_agy(
    prompt: str,
    *,
    timeout: float = TASK_TIMEOUT_SECONDS,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    secrets: SecretRegistry | None = None,
    logger: logging.Logger | None = None,
) -> ProviderResponse:
    """Invocă `agy -p ... --mode auto` fără shell, cu timeout și răspuns redactat."""
    binary = find_cli("agy")
    if not binary:
        return ProviderResponse(ok=False, error="agy nu este instalat")
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            "-p",
            prompt + GITHUB_SUFFIX,
            "--dangerously-skip-permissions",
            "--mode",
            "auto",
            "--output-format",
            "json",
            cwd=cwd,
            env=env if env is not None else task_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        await kill_on_timeout(proc)
        return ProviderResponse(ok=False, error="timeout", status_code=408)
    except OSError as exc:
        await kill_on_timeout(proc)
        if logger is not None and secrets is not None:
            logger.error("Eroare la pornirea agy: %s", redact_exception(exc, secrets))
        return ProviderResponse(ok=False, error=friendly_error_message())

    stdout_text = stdout.decode("utf-8", "replace")
    stderr_text = stderr.decode("utf-8", "replace")
    extracted = None
    try:
        obj = json.loads(stdout_text.strip())
        if isinstance(obj, dict):
            for key in ("response", "result", "text", "message", "output"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    extracted = val
                    break
    except (ValueError, json.JSONDecodeError):
        extracted = None
    if extracted is None:
        extracted = strip_ansi(stdout_text)
    combined = stdout_text + "\n" + stderr_text
    text = secrets.redact(extracted) if secrets is not None else extracted
    text = strip_ansi(text)
    if proc.returncode != 0:
        check_text = secrets.redact(combined) if secrets is not None else combined
        if any(marker in check_text.lower() for marker in RATE_LIMIT_MARKERS) or any(marker in text.lower() for marker in RATE_LIMIT_MARKERS):
            return ProviderResponse(
                ok=False,
                error=f"rate-limit: {text[:140]}" if text else "rate-limit",
                status_code=429,
                retry_after=extract_retry_after_seconds(check_text),
            )
        return ProviderResponse(ok=False, error=text[:200] or friendly_error_message())
    if any(marker in text.lower() for marker in RATE_LIMIT_MARKERS) or any(marker in combined.lower() for marker in RATE_LIMIT_MARKERS):
        return ProviderResponse(
            ok=False,
            error=f"rate-limit: {text[:140]}" if text else "rate-limit",
            status_code=429,
            retry_after=extract_retry_after_seconds(combined),
        )
    return ProviderResponse(
        ok=True,
        text=text or "✅ Acțiune GitHub finalizată (fără output).",
        provider="agy",
    )


GITHUB_RUNNERS: dict[str, GithubProvider] = {
    "opencode": run_opencode,
    "kilo": run_kilo,
    "agy": run_agy,
}


async def run_github_chain(
    prompt: str,
    *,
    chain: tuple[str, ...],
    timeout: float = TASK_TIMEOUT_SECONDS,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    secrets: SecretRegistry | None = None,
    logger: logging.Logger | None = None,
    limit_registry: CliLimitRegistry | None = None,
) -> ProviderResponse:
    """Rulează lanțul configurat; sare peste CLI-urile cu limită activă (#214)."""
    rate_limited = False
    skipped_limited = False
    for provider in chain:
        if limit_registry is not None and limit_registry.is_limited(provider):
            skipped_limited = True
            if logger is not None:
                logger.warning(
                    "Sar peste %s în lanțul GitHub: limită cunoscută (reîncercare peste ~%ds).",
                    provider,
                    int(limit_registry.remaining_seconds(provider)),
                )
            continue
        response = await GITHUB_RUNNERS[provider](
            prompt, timeout=timeout, cwd=cwd, env=env, secrets=secrets
        )
        if response.ok:
            if limit_registry is not None:
                limit_registry.record_success(provider)
            return response
        if response.status_code == 429 and limit_registry is not None:
            limit_registry.record_limit(
                provider,
                reason=response.error or "rate-limit",
                retry_after=response.retry_after
                or extract_retry_after_seconds(response.error or ""),
            )
        if response.status_code == 429 or (response.error or "").endswith("nu este instalat"):
            rate_limited = rate_limited or response.status_code == 429
            if logger is not None:
                logger.warning("Fallback de la %s la următorul provider.", provider)
            continue
        return response
    if rate_limited or skipped_limited:
        # Fără retry_after spre dispatch: backoff-ul CLI stă în registru, nu în cooldown-ul global (#214).
        return ProviderResponse(ok=False, error="rate-limit", status_code=429)
    return ProviderResponse(ok=False, error=friendly_error_message())


def register(
    registry: CommandRegistry,
    *,
    role_text: str = "",
    provider_call: Callable[[str], Awaitable[ProviderResponse]] | None = None,
    chain: tuple[str, ...] | None = None,
    main_env: Path = MAIN_ENV,
    cooldown: Cooldown,
    limits: ResourceLimits,
    secrets: SecretRegistry,
    logger: logging.Logger,
    dispatch=dispatch_message,
    limit_registry: CliLimitRegistry | None = None,
) -> None:
    active_chain = chain if chain is not None else github_chain(main_env)
    active_limits = (
        limit_registry if limit_registry is not None else CliLimitRegistry(None, secrets=secrets)
    )

    async def default_call(prompt: str) -> ProviderResponse:
        return await run_github_chain(
            prompt,
            chain=active_chain,
            timeout=TASK_TIMEOUT_SECONDS,
            secrets=secrets,
            logger=logger,
            limit_registry=active_limits,
        )

    call = provider_call or default_call

    async def handler(content: str) -> str:
        parts = content.split(None, 1)
        prompt = parts[1].strip() if len(parts) > 1 else ""
        if not prompt:
            # #138: returnări timpurii fără dispatch_message → aplică aceeași gardă de cooldown.
            if not cooldown.allow():
                return ""
            return "⚠️ Folosire: `!github <prompt>`"
        if provider_call is None and not any(find_cli(name) for name in active_chain):
            if not cooldown.allow():
                return ""
            return "⚠️ Niciun CLI configurat nu este instalat; rulează install.sh (sau verifică TASK_PROVIDERS)."

        async def github_provider(raw_prompt: str) -> ProviderResponse:
            built = build_task_prompt(raw_prompt, role_text, limits.max_input_chars, secrets=secrets)
            return await call(built)

        result = await dispatch(
            prompt,
            provider_call=github_provider,
            cooldown=cooldown,
            max_input_chars=limits.max_input_chars,
            secrets=secrets,
            logger=logger,
        )
        if result.cooldown_extend is not None:
            cooldown.extend(result.cooldown_extend)
        return "\n".join(result.replies)

    registry.register(
        Command(
            name="github",
            handler=handler,
            description="acțiuni GitHub prin OpenCode → Kilo → agy + tool-uri GitHub (tools/github.py)",
        )
    )
