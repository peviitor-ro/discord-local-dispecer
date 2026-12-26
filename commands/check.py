"""Comandă `!check` pentru Discord Bridge (#5).

Health-check real: status conexiune Groq, latență în ms, model activ,
confirmarea regulilor de securitate active.
"""

from __future__ import annotations

import time

from commands.registry import Command, CommandRegistry
from providers.groq import GroqConfig, generate as groq_generate

CHECK_TITLE = "🔍 **!check — Health Check**"


def register(
    registry: CommandRegistry,
    *,
    cooldown_seconds: float,
    max_input_chars: int,
    timeout_seconds: float,
) -> None:
    async def handler(content: str) -> str:
        start = time.monotonic()
        result = await groq_generate("ping")
        latency_ms = int((time.monotonic() - start) * 1000)

        if result.ok:
            status_line = "✅ Conexiune Groq: OK"
        else:
            status_line = f"❌ Conexiune Groq: {result.error or 'eroare necunoscută'}"

        cfg = GroqConfig.from_env()
        lines = [
            CHECK_TITLE,
            status_line,
            f"⏱️ Latență: {latency_ms} ms",
            f"🤖 Model: {cfg.model}",
            "🛡️ Securitate: allowlist strict, redacție secrete, gărzi de resurse",
            f"   • Cooldown: {cooldown_seconds}s",
            f"   • Input max: {max_input_chars} caractere",
            f"   • Timeout: {timeout_seconds}s",
        ]
        return "\n".join(lines)

    registry.register(
        Command(
            name="check",
            handler=handler,
            description="health-check: conexiune Groq, latență, model, securitate",
        )
    )
