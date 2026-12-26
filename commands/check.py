"""Comandă `!check` pentru Discord Bridge (#5).

Health-check real: status conexiune Groq, latență în ms, model activ,
confirmarea regulilor de securitate active.

Trece prin aceleași gărzi cooldown / trunchiere / redacție / paginare ca
fluxul mesajelor normale (prin primitivele din dispatch_message), astfel
încât !check nu contură securitatea.
"""

from __future__ import annotations

import time

from commands.registry import Command, CommandRegistry
from commands.dispatch import split_for_discord
from providers.groq import GroqConfig, ProviderResponse, generate as groq_generate
from security.redaction import friendly_error_message
from security.resource_guards import (
    RATE_LIMIT_MESSAGE,
    Cooldown,
    truncate_input,
    safe_error_message,
)

CHECK_TITLE = "🔍 **!check — Health Check**"


def _safe_provider_error(error: str | None, status_code: int | None) -> str:
    if status_code == 429:
        return RATE_LIMIT_MESSAGE
    return friendly_error_message()


def register(
    registry: CommandRegistry,
    *,
    cooldown: Cooldown,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
    secrets,
    logger,
) -> None:
    async def handler(content: str) -> str:
        # ── Cooldown (aceeasi garda ca dispatch_message) ──
        allow = getattr(cooldown, "allow", None)
        if not callable(allow) or not allow():
            return ""

        # ── Trunchiere input ("ping" e scurt, dar aplicam pentru consistenta) ──
        truncated, _ = truncate_input("ping", max_input_chars)

        # ── Apel Groq cu latență ──
        start = time.monotonic()
        response: ProviderResponse = await groq_generate(truncated)
        latency_ms = int((time.monotonic() - start) * 1000)

        if response.ok:
            text = secrets.redact((response.text or "").strip())
            chunks = split_for_discord(text) or (friendly_error_message(),)
            cfg = GroqConfig.from_env()
            lines = [
                CHECK_TITLE,
                "✅ Conexiune Groq: OK",
                f"⏱️ Latență: {latency_ms} ms",
                f"🤖 Model: {cfg.model}",
                "🛡️ Securitate: allowlist strict, redacție secrete, gărzi de resurse",
                f"   • Cooldown: {cooldown_seconds}s",
                f"   • Input max: {max_input_chars} caractere",
                f"   • Timeout: {timeout_seconds}s",
                "",
                "💬 Răspuns de test:",
            ]
            lines.extend(chunks)
            return "\n".join(lines)

        # ── Eroare: mesaj sigur + extend cooldown pe 429 ──
        status_code = getattr(response, "status_code", None)
        retry_after = getattr(response, "retry_after", None)
        if isinstance(retry_after, (int, float)):
            cooldown.extend(retry_after)
        logger.error("Eroare !check: %s", secrets.redact(str(response.error or "necunoscută")))
        return _safe_provider_error(
            response.error if isinstance(response.error, str) else None, status_code
        )

    registry.register(
        Command(
            name="check",
            handler=handler,
            description="health-check: conexiune Groq, latență, model, securitate",
        )
    )
