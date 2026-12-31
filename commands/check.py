"""Comandă `!check` (#37, #97, #101): health-check prin `dispatch_message`.

Afișează ordinea de fallback, starea fiecărui provider și modelele
configurate per provider (fără chei/tokenuri, fără apeluri LLM suplimentare).
Păstrează un singur apel `dispatch_message` (o singură consumare de cooldown,
redacție și paginare). Mesajele normale nu se schimbă.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from typing import Awaitable, Callable

from commands.dispatch import DispatchResult, dispatch_message
from commands.task import find_cli, task_env
from commands.registry import Command, CommandRegistry
from providers.base import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse, max_retry_after
from providers.fallback import PROVIDER_ORDER
from providers.groq import DEFAULT_FALLBACK_MODELS, ENV_FILE as GROQ_ENV, GroqConfig
from providers.openrouter import (
    DEFAULT_FREE_MODELS,
    ENV_FILE as OPENROUTER_ENV,
    OpenRouterConfig,
)
from security.resource_guards import TIMEOUT_MESSAGE

CHECK_TITLE = "🔍 **!check — Health Check**"
FALLBACK_LABEL = {"openrouter": "OpenRouter", "groq": "Groq"}
ProviderCall = Callable[[str], Awaitable[ProviderResponse]]
ProviderCalls = dict[str, ProviderCall]


def _provider_label(name: str) -> str:
    return FALLBACK_LABEL.get(name, name)


def _fallback_order_line() -> str:
    return "🔁 Ordine fallback: " + " → ".join(_provider_label(n) for n in PROVIDER_ORDER)


async def _gh_auth() -> str:
    """Autentificare `gh`: returnează contul sau 'neautentificat' / 'neinstalat'."""
    if not shutil.which("gh"):
        return "neinstalat"
    try:
        proc = await asyncio.create_subprocess_exec(
            "gh", "auth", "status",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
    except (OSError, asyncio.TimeoutError):
        return "neautentificat"
    if proc.returncode != 0:
        return "neautentificat"
    text = stdout.decode("utf-8", "replace")
    for line in text.splitlines():
        if "account" in line.lower():
            token = line.split("account", 1)[-1].strip()
            name = token.split()[0] if token.split() else "?"
            return f"autentificat ({name})"
    return "autentificat"


async def _gh_quota() -> str:
    """Cotă API `gh` (core): 'used/limit' sau 'necunoscută'."""
    if not shutil.which("gh"):
        return "necunoscută"
    try:
        proc = await asyncio.create_subprocess_exec(
            "gh", "api", "rate_limit",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
    except (OSError, asyncio.TimeoutError):
        return "necunoscută"
    if proc.returncode != 0:
        return "necunoscută"
    try:
        data = json.loads(stdout.decode("utf-8", "replace"))
        core = data.get("resources", {}).get("core", {})
        used = core.get("used", 0)
        limit = core.get("limit", 0)
        return f"{used}/{limit}"
    except (ValueError, KeyError, TypeError, AttributeError):
        return "necunoscută"


async def _agy_auth() -> str:
    """Autentificare `agy`: returnează starea sau 'neinstalat' / 'neautentificat'."""
    binary = find_cli("agy")
    if not binary:
        return "neinstalat"
    try:
        proc = await asyncio.create_subprocess_exec(
            binary, "login", "--status",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=10.0)
    except (OSError, asyncio.TimeoutError):
        return "neautentificat"
    text = (stdout.decode("utf-8", "replace") + stderr.decode("utf-8", "replace")).lower()
    if proc.returncode != 0 or "error" in text:
        return "neautentificat"
    if "account" in text or "logged" in text or "login" in text:
        return "autentificat"
    return "neautentificat"


async def _agy_quota() -> str:
    """Cotă `agy`: valoare citită sau 'necunoscută'."""
    binary = find_cli("agy")
    if not binary:
        return "necunoscută"
    try:
        proc = await asyncio.create_subprocess_exec(
            binary, "usage",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=10.0)
    except (OSError, asyncio.TimeoutError):
        proc.kill()
        return "necunoscută"
    if proc.returncode != 0:
        return "necunoscută"
    value = stdout.decode("utf-8", "replace").strip()
    if not value or "error" in value.lower():
        return "necunoscută"
    return value[:120]


async def _cli_detail(name: str) -> str:
    """Stare detaliată pentru un CLI: binar + autentificare + cotă."""
    if name == "gh":
        auth = await _gh_auth()
        quota = await _gh_quota()
        return f"gh: {auth}, cotă {quota}"
    if name == "agy":
        auth = await _agy_auth()
        quota = await _agy_quota()
        return f"agy: {auth}, cotă {quota}"
    binary = find_cli(name)
    return f"{name}: {'instalat' if binary else 'neinstalat'}"


def _provider_config(name: str) -> tuple[str, str, str]:
    """Returnează (model, status, fallback_modele) din configurația providerului.

    Nicio cheie API nu e afișată: statusul se deduce doar din prezența cheii.
    """
    if name == "openrouter":
        config = OpenRouterConfig.from_env(OPENROUTER_ENV)
        status = "configurat" if config.api_key else "neconfigurat"
        return config.model, status, ", ".join(DEFAULT_FREE_MODELS)
    if name == "groq":
        config = GroqConfig.from_env(GROQ_ENV)
        status = "configurat" if config.api_key else "neconfigurat"
        return config.model, status, ", ".join(DEFAULT_FALLBACK_MODELS)
    return "", "necunoscut", ""


def _config_section() -> list[str]:
    lines: list[str] = ["📋 Modele configurate:"]
    for name in PROVIDER_ORDER:
        label = _provider_label(name)
        model, status, fallback = _provider_config(name)
        line = f"   • {label}: {model} — {status}"
        if fallback:
            line += f" (fallback: {fallback})"
        lines.append(line)
    return lines


async def _probe_all(
    prompt: str,
    provider_calls: ProviderCalls,
    *,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
) -> ProviderResponse:
    """Rulează `prompt` pe fiecare provider din `PROVIDER_ORDER` și raportează fiecare."""
    results: dict[str, tuple[ProviderResponse, int]] = {}

    for name in PROVIDER_ORDER:
        call = provider_calls.get(name)
        start = time.monotonic()
        if call is None:
            response = ProviderResponse(
                ok=False,
                error=PROVIDER_NOT_CONFIGURED_MESSAGE,
                provider=name,
            )
        else:
            try:
                response = await asyncio.wait_for(call(prompt), timeout=timeout_seconds)
            except asyncio.TimeoutError:
                response = ProviderResponse(
                    ok=False, error=TIMEOUT_MESSAGE, status_code=408, provider=name
                )
            except Exception:
                response = ProviderResponse(ok=False, provider=name)
        latency_ms = int((time.monotonic() - start) * 1000)
        results[name] = (response, latency_ms)

    lines: list[str] = [CHECK_TITLE, _fallback_order_line(), ""]
    lines.append(f"⏱️ Timeout: {timeout_seconds}s")
    lines.append("")

    winner_text = ""
    for name in PROVIDER_ORDER:
        response, latency_ms = results[name]
        label = _provider_label(name)
        if response.ok:
            model_label = response.model or "necunoscut"
            lines.append(f"✅ {label}: OK ({latency_ms} ms, {model_label})")
            if not winner_text:
                winner_text = (response.text or "").strip()
        else:
            lines.append(f"❌ {label}: eșec ({latency_ms} ms)")

    lines.extend([""] + _config_section())

    cli_details = await asyncio.gather(
        *(_cli_detail(name) for name in ("gh", "agy", "opencode", "kilo"))
    )
    lines.append("🛠️ CLI-uri:")
    lines.extend(f"  • {detail}" for detail in cli_details)

    lines.extend(["", "🛡️ Securitate: allowlist strict, redacție secrete, gărzi de resurse", f"   • Cooldown: {cooldown_seconds}s", f"   • Input max: {max_input_chars} caractere", "", "💬 Răspuns de test:"])
    if winner_text:
        lines.append(winner_text)

    all_failed = all(not response.ok for response, _ in results.values())
    return ProviderResponse(
        ok=True,
        text="\n".join(lines),
        # Raportul ajunge pe Discord; retry_after e propagat către cooldown
        # prin dispatch_message, exact ca la mesajele normale (#133).
        retry_after=(
            max_retry_after(*(response.retry_after for response, _ in results.values()))
            if all_failed
            else None
        ),
        provider="fallback",
        model="multi",
    )


def register(
    registry: CommandRegistry,
    *,
    provider_calls: ProviderCalls,
    cooldown: object,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
    secrets,
    logger: logging.Logger,
) -> None:
    async def handler(content: str) -> str:
        result: DispatchResult = await dispatch_message(
            "ping",
            provider_call=lambda prompt: _probe_all(
                prompt,
                provider_calls,
                cooldown_seconds=cooldown_seconds,
                max_input_chars=max_input_chars,
                timeout_seconds=timeout_seconds,
            ),
            cooldown=cooldown,
            max_input_chars=max_input_chars,
            secrets=secrets,
            logger=logger,
        )
        if result.cooldown_extend is not None:
            extend = getattr(cooldown, "extend", None)
            if callable(extend):
                extend(result.cooldown_extend)
        return "\n".join(result.replies)

    registry.register(
        Command(
            name="check",
            handler=handler,
            description="health-check: conexiune LLM, latență, model, securitate",
        )
    )
