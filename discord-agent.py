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
from collections.abc import Awaitable, Callable
from pathlib import Path

import discord
from dotenv import dotenv_values

from commands.check import register as register_check
from commands.dispatch import dispatch_message, split_for_discord
from commands.help import register as register_help
from commands.registry import Command, CommandRegistry
from providers.groq import ProviderResponse, close_client, generate as groq_generate
from security.allowlist import Allowlist, is_message_allowed, load_allowlist
from security.redaction import (
    SecretRegistry,
    configure_safe_logging,
    friendly_error_message,
    redact_exception,
)
from security.resource_guards import Cooldown, ResourceLimits

ROOT_DIR = Path(__file__).resolve().parent
MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = ROOT_DIR / "providers" / "groq.env"
ROLE_FILE = ROOT_DIR / "rol_agent.info"

secrets = SecretRegistry.from_env(MAIN_ENV, GROQ_ENV)
configure_safe_logging(secrets)
logger = logging.getLogger("discord_bridge")


def load_role_text() -> str:
    """Încarcă rolul agentului din rol_agent.info, fără secrete."""
    try:
        return ROLE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        logger.warning("rol_agent.info gol sau lipsă; se folosește rol implicit.")
        return ""


def build_command_registry(
    role_text: str,
    limits: ResourceLimits,
    cooldown: Cooldown,
) -> CommandRegistry:
    """Construiește registry-ul de comenzi cu !help și !check."""
    registry = CommandRegistry()
    register_help(registry, role_text, secrets=secrets)
    register_check(
        registry,
        cooldown=cooldown,
        cooldown_seconds=limits.cooldown_seconds,
        max_input_chars=limits.max_input_chars,
        timeout_seconds=limits.timeout_seconds,
        secrets=secrets,
        logger=logger,
    )
    return registry


def _none_mentions() -> discord.AllowedMentions:
    return discord.AllowedMentions.none()


class AgentHandler:
    """Logica mesajelor agentului, testabilă fără un client Discord real."""

    def __init__(
        self,
        *,
        allowlist: Allowlist,
        limits: ResourceLimits,
        cooldown: Cooldown,
        registry: CommandRegistry,
        secrets: SecretRegistry,
        logger: logging.Logger,
        provider_call: Callable[[str], Awaitable[ProviderResponse]] = groq_generate,
    ) -> None:
        self.allowlist = allowlist
        self.limits = limits
        self.cooldown = cooldown
        self.registry = registry
        self.secrets = secrets
        self.logger = logger
        self.provider_call = provider_call

    async def on_ready(self) -> None:
        self.logger.info("Agent pornit cu allowlist activ (canal + utilizator).")

    async def _send_replies(self, channel, replies) -> None:
        """Trimite răspunsuri paginate, rezistente la erori de send individuale (#35)."""
        for reply in replies:
            for chunk in split_for_discord(reply):
                try:
                    await channel.send(chunk, allowed_mentions=_none_mentions())
                except Exception as exc:
                    self.logger.error(
                        "Eroare la trimiterea răspunsului pe Discord: %s",
                        redact_exception(exc, self.secrets),
                    )

    async def on_message(self, message: discord.Message) -> None:
        # ── Guard unic la intrare: tot restul e ignorat silențios ──
        if not is_message_allowed(message, self.allowlist):
            return

        content = message.content or ""

        # ── Mesaje goale / doar atașamente → mesaj politicos text-only ──
        if not content.strip():
            if message.attachments:
                await self._send_replies(
                    message.channel,
                    ("⚠️ În v0.0.2 suportul e text-only: atașamentele nu sunt procesate.",),
                )
            return

        # ── Comenzi !help / !check ──
        if content.startswith("!"):
            parts = content[1:].split(None, 1)
            cmd = self.registry.get(parts[0].lower())
            if cmd is None:
                await self._send_replies(
                    message.channel,
                    (f"⚠️ Comandă necunoscută: `!{parts[0]}`. Folosește `!help`.",),
                )
                return
            async with message.channel.typing():
                try:
                    reply = await cmd.handler(content)
                    if reply:
                        await self._send_replies(message.channel, (reply,))
                except Exception as exc:
                    self.logger.error("Eroare handler comandă: %s", redact_exception(exc, self.secrets))
                    await self._send_replies(message.channel, (friendly_error_message(),))
            return

        # ── Mesaj obișnuit → Groq prin dispecer, cu indicator typing ──
        async with message.channel.typing():
            result = await dispatch_message(
                content,
                provider_call=self.provider_call,
                cooldown=self.cooldown,
                max_input_chars=self.limits.max_input_chars,
                secrets=self.secrets,
                logger=self.logger,
            )
            if result.cooldown_extend is not None:
                self.cooldown.extend(result.cooldown_extend)
        await self._send_replies(message.channel, result.replies)


def build_client(
    *,
    allowlist: Allowlist,
    limits: ResourceLimits,
    cooldown: Cooldown,
    registry: CommandRegistry,
    secrets: SecretRegistry,
    logger: logging.Logger,
    provider_call: Callable[[str], Awaitable[ProviderResponse]] = groq_generate,
) -> discord.Client:
    """Construiește un client Discord cu handlerii de nivel superior."""
    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    handler = AgentHandler(
        allowlist=allowlist,
        limits=limits,
        cooldown=cooldown,
        registry=registry,
        secrets=secrets,
        logger=logger,
        provider_call=provider_call,
    )
    client.event(handler.on_message)
    client.event(handler.on_ready)
    return client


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
    registry = build_command_registry(load_role_text(), limits, cooldown)
    client = build_client(
        allowlist=allowlist,
        limits=limits,
        cooldown=cooldown,
        registry=registry,
        secrets=secrets,
        logger=logger,
    )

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
