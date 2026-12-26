# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "discord.py",
#     "python-dotenv",
#     "httpx",
# ]
# ///

"""Discord Bridge v0.0.2 — punct de intrare.

Securitate: allowlist strict (#1), redactare secrete (#2), gărzi de resurse (#3)
și provider Groq async (#4) prin dispecerul de mesaje.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import discord
from dotenv import dotenv_values

from commands.dispatch import dispatch_message
from providers.groq import close_client, generate as groq_generate
from security.allowlist import is_message_allowed, load_allowlist
from security.redaction import (
    SecretRegistry,
    configure_safe_logging,
    redact_exception,
)
from security.resource_guards import Cooldown, ResourceLimits

ROOT_DIR = Path(__file__).resolve().parent
MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = ROOT_DIR / "providers" / "groq.env"

secrets = SecretRegistry.from_env(MAIN_ENV, GROQ_ENV)
configure_safe_logging(secrets)
logger = logging.getLogger("discord_bridge")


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
        result = await dispatch_message(
            message.content,
            provider_call=groq_generate,
            cooldown=cooldown,
            max_input_chars=limits.max_input_chars,
            secrets=secrets,
            logger=logger,
        )
        if result.cooldown_extend is not None:
            cooldown.extend(result.cooldown_extend)
        allowed_mentions = discord.AllowedMentions.none()
        for reply in result.replies:
            await message.channel.send(reply, allowed_mentions=allowed_mentions)

    @client.event
    async def on_ready() -> None:
        logger.info("Agent pornit cu allowlist activ (canal + utilizator).")

    try:
        await client.start(token)
    finally:
        # Închide httpx.AsyncClient partajat la oprirea serviciului.
        await close_client()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        raise
    except BaseException as exc:
        _handle_fatal(exc)
        sys.exit(1)
