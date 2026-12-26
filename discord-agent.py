# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "discord.py",
#     "python-dotenv",
#     "httpx",
# ]
# ///

"""Discord Local Dispecer v0.0.2 — punct de intrare.

Securitate: allowlist strict (#1), redactare secrete (#2) și gărzi de resurse
(cooldown / limită input / timeout & rate limit, #3).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import discord
from dotenv import dotenv_values

from security.allowlist import is_message_allowed, load_allowlist
from security.redaction import (
    SecretRegistry,
    configure_safe_logging,
    redact_exception,
)
from security.resource_guards import (
    Cooldown,
    ResourceLimits,
    TRUNCATION_NOTICE,
    extract_retry_after,
    safe_error_message,
    truncate_input,
)

ROOT_DIR = Path(__file__).resolve().parent
MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = ROOT_DIR / "providers" / "groq.env"

secrets = SecretRegistry.from_env(MAIN_ENV, GROQ_ENV)
configure_safe_logging(secrets)
logger = logging.getLogger("discord_local_dispecer")


def _handle_fatal(exc: BaseException) -> None:
    """Eroare fatală la pornire: log și stderr redactate, fără traceback brut."""
    message = redact_exception(exc, secrets)
    logger.error("Pornire eșuată: %s", message)
    print(f"❌ {message}", file=sys.stderr)


async def main() -> None:
    env = dotenv_values(MAIN_ENV)
    token = (env.get("DISCORD_TOKEN") or "").strip()
    del env
    if not token:
        raise RuntimeError("DISCORD_TOKEN lipsește din .env")

    allowlist = load_allowlist(MAIN_ENV)
    limits = ResourceLimits.from_env(MAIN_ENV, GROQ_ENV)
    cooldown = Cooldown(limits.cooldown_seconds)
    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)

    @client.event
    async def on_message(message: discord.Message) -> None:
        # ── Guard unic la intrare: tot restul e ignorat silențios ──
        if not is_message_allowed(message, allowlist):
            return
        # ── Anti-spam: fără call API în timpul cooldown-ului ──
        if not cooldown.allow():
            logger.debug("Mesaj ignorat: cooldown activ (fără conținut în log).")
            return

        content, was_truncated = truncate_input(message.content, limits.max_input_chars)
        if was_truncated:
            await message.channel.send(TRUNCATION_NOTICE.format(max_chars=limits.max_input_chars))

        try:
            # Bricks următoare: comenzi + provider Groq (#4, #5)
            # Providerul va folosi `content` și `httpx.Timeout(limits.timeout_seconds)`.
            pass
        except Exception as exc:
            logger.error("Eroare la procesare: %s", redact_exception(exc, secrets))
            retry_after = extract_retry_after(exc)
            if retry_after is not None:
                cooldown.extend(retry_after)
            await message.channel.send(safe_error_message(exc))

    @client.event
    async def on_ready() -> None:
        logger.info("Agent pornit cu allowlist activ (canal + utilizator).")

    await client.start(token)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        raise
    except BaseException as exc:
        _handle_fatal(exc)
        sys.exit(1)
