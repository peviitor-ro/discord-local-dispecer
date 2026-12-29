"""Comanda `!task` (#107, #108): rulează promptul de pe Discord prin agenți CLI.

Lanț de fallback la limită zilnică: OpenCode → Kilo (`agy` e fallback final în `!github`, #109/#111).
Tool-urile GitHub sunt expuse în `tools/github.py` și apelate de agent prin
`python tools/github.py ...` (gh/git cu argv validat, fără shell).
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
from pathlib import Path
from typing import Awaitable, Callable

from commands.dispatch import dispatch_message
from commands.registry import Command, CommandRegistry
from providers.base import ProviderResponse
from security.config import DEFAULT_TASK_PROVIDERS, parse_provider_list
from security.env import read_env_values
from security.redaction import SecretRegistry, friendly_error_message
from security.resource_guards import Cooldown, ResourceLimits, truncate_input

ROOT_DIR = Path(__file__).resolve().parent.parent
MAIN_ENV = ROOT_DIR / ".env"
TASK_TIMEOUT_SECONDS = 300.0
RATE_LIMIT_MARKERS = (
    "daily limit", "quota exceeded", "rate limit exceeded", "usage limit", "limit reached",
)

TASK_INSTRUCTIONS = (
    "Ai la dispoziție tool-ul local `python tools/github.py` pentru acțiuni GitHub "
    "(doar când utilizatorul le cere explicit):\n"
    "  issue-create --title \"...\" --body \"...\" [--repo owner/name] [--cwd <subfolder>]\n"
    "  issue-comment --number <n> --body \"...\" [--repo owner/name] [--cwd <subfolder>]\n"
    "  commit-push --message \"...\" --path <fișier> [--path <fișier> ...] [--cwd <subfolder>]\n"
    "  pr-create --title \"...\" --body \"...\" [--base main] [--head <branch>] [--cwd <subfolder>]\n"
    "  repo-clone --repo owner/name --dest <subfolder>\n"
    "  repo-create --name <nume> [--private]\n"
    "După repo-clone, folosește --cwd <subfolder> pentru commit-push / pr-create în clonă.\n"
    "Ai la dispoziție și `python tools/age.py` pentru mesaje/credentiale securizate "
    "(doar la cerere explicită): keygen, pubkey, encrypt --recipient age1..., "
    "decrypt --identity <fișier> --out <fișier>; textul se citește de pe stdin, "
    "iar decriptarea se scrie în fișier, nu la stdout.\n"
    "Lucrează doar în directorul proiectului; nu afișa chei private, identități, "
    "plaintext decriptat, tokeni sau alte secrete."
)

TaskProvider = Callable[[str], Awaitable[ProviderResponse]]
TASK_CHAIN: tuple[str, ...] = DEFAULT_TASK_PROVIDERS


def load_task_chain(main_env: Path = MAIN_ENV) -> tuple[str, ...]:
    """Citește ordinea providerilor din .env (TASK_PROVIDERS), fără a loga valori."""
    return parse_provider_list(read_env_values(main_env).get("TASK_PROVIDERS"))


def find_cli(provider: str) -> str | None:
    """Găsește binarul în PATH sau în locațiile instalate local de #104."""
    home = Path.home()
    candidates = (
        provider,
        str(home / ".local" / "bin" / provider),
        str(home / f".{provider}" / "bin" / provider),
    )
    for candidate in candidates:
        if shutil.which(candidate) or (
            Path(candidate).is_file() and os.access(candidate, os.X_OK)
        ):
            return candidate
    return None


def find_opencode() -> str | None:
    return find_cli("opencode")


def find_kilo() -> str | None:
    return find_cli("kilo")


def build_task_prompt(
    user_prompt: str,
    role_text: str = "",
    max_input_chars: int = 8000,
    secrets: SecretRegistry | None = None,
) -> str:
    """Asamblează rolul (redactat, #129) + instrucțiunile + cererea (trunchiată)."""
    prompt, _ = truncate_input(user_prompt.strip(), max_input_chars)
    registry = secrets or SecretRegistry()
    safe_role = registry.redact(role_text.strip()) if role_text else ""
    parts = [part.strip() for part in (safe_role, TASK_INSTRUCTIONS) if part and part.strip()]
    parts.append(f"Cerere: {prompt}")
    return "\n\n".join(parts)


# #142: allowlist de variabile moștenite de subprocessele CLI (defense-in-depth).
TASK_ENV_ALLOWLIST = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "GH_CONFIG_DIR",
        "GIT_CONFIG_GLOBAL",
        "XDG_CONFIG_HOME",
    }
)


def task_env() -> dict[str, str]:
    """Mediu minim cu allowlist + CLI-urile locale + cache/data în proiect (#142)."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key in TASK_ENV_ALLOWLIST or key.startswith("LC_")
    }
    home = Path.home()
    extra_paths = (home / ".local" / "bin", home / ".opencode" / "bin", home / ".kilo" / "bin")
    env["PATH"] = ":".join(str(path) for path in extra_paths) + ":" + env.get("PATH", "")
    env["XDG_CACHE_HOME"] = str(ROOT_DIR / ".opencode-cache")
    env["XDG_DATA_HOME"] = str(ROOT_DIR / ".opencode-data")
    return env


async def kill_on_timeout(proc: asyncio.subprocess.Process | None) -> None:
    """Ucide procesul și grupul său la timeout, apoi îl așteaptă (#130)."""
    if proc is None or proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await proc.wait()
    except ProcessLookupError:
        pass


async def run_agent(
    prompt: str,
    *,
    provider: str,
    timeout: float = TASK_TIMEOUT_SECONDS,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    secrets: SecretRegistry | None = None,
) -> ProviderResponse:
    """Invocă `<provider> run --auto` fără shell, cu timeout și răspuns redactat."""
    finder = find_opencode if provider == "opencode" else find_kilo
    binary = finder()
    if not binary:
        return ProviderResponse(ok=False, error=f"{provider} nu este instalat")
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            binary, "run", "--auto", prompt,
            cwd=cwd,
            env=env if env is not None else task_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        await kill_on_timeout(proc)
        return ProviderResponse(ok=False, error=friendly_error_message())
    except OSError:
        await kill_on_timeout(proc)
        return ProviderResponse(ok=False, error=friendly_error_message())

    raw = (stdout + stderr).decode("utf-8", "replace").strip()
    text = secrets.redact(raw) if secrets is not None else raw
    if proc.returncode != 0:
        # Semnal curat pentru fallback-ul #108 (Kilo) la limită zilnică.
        if any(marker in text.lower() for marker in RATE_LIMIT_MARKERS):
            return ProviderResponse(ok=False, error="rate-limit", status_code=429)
        return ProviderResponse(ok=False, error=text[:200] or friendly_error_message())
    return ProviderResponse(
        ok=True,
        text=text or "✅ Task finalizat (fără output).",
        provider=provider,
    )


async def run_opencode(prompt: str, **kwargs) -> ProviderResponse:
    return await run_agent(prompt, provider="opencode", **kwargs)


async def run_kilo(prompt: str, **kwargs) -> ProviderResponse:
    return await run_agent(prompt, provider="kilo", **kwargs)


async def run_task_chain(
    prompt: str,
    *,
    chain: tuple[str, ...] = TASK_CHAIN,
    timeout: float = TASK_TIMEOUT_SECONDS,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    secrets: SecretRegistry | None = None,
    logger: logging.Logger | None = None,
) -> ProviderResponse:
    """Rulează lanțul OpenCode → Kilo; face fallback doar la limită / CLI lipsă."""
    runners = {"opencode": run_opencode, "kilo": run_kilo}
    rate_limited = False
    for provider in chain:
        response = await runners[provider](
            prompt, timeout=timeout, cwd=cwd, env=env, secrets=secrets
        )
        if response.ok:
            return response
        if response.status_code == 429:
            rate_limited = True
            if logger is not None:
                logger.warning("Limită zilnică la %s; încerc următorul provider.", provider)
            continue
        if response.error and response.error.endswith("nu este instalat"):
            if logger is not None:
                logger.warning("CLI %s lipsește; încerc următorul provider.", provider)
            continue
        return response
    if rate_limited:
        return ProviderResponse(ok=False, error="rate-limit", status_code=429)
    return ProviderResponse(ok=False, error=friendly_error_message())


def register(
    registry: CommandRegistry,
    *,
    role_text: str = "",
    provider_call: TaskProvider | None = None,
    cooldown: Cooldown,
    limits: ResourceLimits,
    secrets: SecretRegistry,
    logger: logging.Logger,
    dispatch: Callable = dispatch_message,
    chain: tuple[str, ...] | None = None,
    main_env: Path = MAIN_ENV,
) -> None:
    active_chain = chain if chain is not None else load_task_chain(main_env)

    async def default_chain(prompt: str) -> ProviderResponse:
        return await run_task_chain(prompt, chain=active_chain, secrets=secrets, logger=logger)

    call = provider_call or default_chain

    async def handler(content: str) -> str:
        parts = content.split(None, 1)
        prompt = parts[1].strip() if len(parts) > 1 else ""
        if not prompt:
            # #138: returnare timpurie fără dispatch_message → aplică aceeași gardă de cooldown.
            if not cooldown.allow():
                return ""
            return "⚠️ Folosește `!task <cerere>`, ex: `!task creează un issue pentru bugul X`."

        async def task_provider(raw_prompt: str) -> ProviderResponse:
            built = build_task_prompt(raw_prompt, role_text, limits.max_input_chars, secrets=secrets)
            return await call(built)

        result = await dispatch(
            prompt,
            provider_call=task_provider,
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
            name="task",
            handler=handler,
            description="rulează o cerere prin OpenCode → Kilo + tool-uri GitHub (tools/github.py)",
        )
    )
