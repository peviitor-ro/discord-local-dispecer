# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "discord.py",
#     "python-dotenv",
#     "httpx",
# ]
# ///

"""Discord Bridge v0.0.3 — punct de intrare.

Securitate: allowlist strict (#1), redactare secrete (#2), gărzi de resurse (#3)
și fallback OpenRouter → Groq (#63) prin dispecerul de mesaje.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import discord
from dotenv import dotenv_values

from commands.check import register as register_check
from commands.dispatch import dispatch_message, split_for_discord
from commands.help import register as register_help
from commands.github import register as register_github
from commands.heal import HEAL_CHANNEL, register as register_heal
from commands.registry import Command, CommandRegistry
from commands.task import LIMITS_STATE_FILE, CliLimitRegistry, register as register_task
from commands.update_llms import register as register_update_llms
from commands.version import register as register_version
from providers.base import ProviderResponse
from providers.fallback import generate as fallback_generate, close_clients
from providers import groq, openrouter
from providers.groq import generate as groq_generate
from providers.openrouter import generate as openrouter_generate
from security.allowlist import Allowlist, is_addressed_to_bot, is_message_allowed, load_allowlist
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
OPENROUTER_ENV = ROOT_DIR / "providers" / "openrouter.env"
ROLE_FILE = ROOT_DIR / "rol_agent.info"

secrets = SecretRegistry.from_env(MAIN_ENV, GROQ_ENV, OPENROUTER_ENV)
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
    provider_call: Callable[[str], Awaitable[ProviderResponse]] = fallback_generate,
) -> CommandRegistry:
    """Construiește registry-ul cu !help, !check, !task, !github, !update-llms și !version."""
    registry = CommandRegistry()
    # #214: același registru de limite CLI (memorie + disc) pentru !task și !github.
    limit_registry = CliLimitRegistry(LIMITS_STATE_FILE, secrets=secrets)
    register_help(registry, role_text, secrets=secrets, cooldown=cooldown)
    register_github(
        registry,
        role_text=role_text,
        logger=logger,
        secrets=secrets,
        cooldown=cooldown,
        limits=limits,
        limit_registry=limit_registry,
    )
    register_check(
        registry,
        # !check sondează doar modelul configurat (fără coada completă, #132).
        provider_calls={
            "openrouter": lambda prompt: openrouter.get_provider().generate(prompt),
            "groq": lambda prompt: groq.get_provider().generate(prompt),
        },
        cooldown=cooldown,
        cooldown_seconds=limits.cooldown_seconds,
        max_input_chars=limits.max_input_chars,
        timeout_seconds=limits.timeout_seconds,
        secrets=secrets,
        logger=logger,
    )
    register_task(
        registry,
        role_text=role_text,
        cooldown=cooldown,
        limits=limits,
        secrets=secrets,
        logger=logger,
        limit_registry=limit_registry,
    )
    register_update_llms(
        registry,
        cooldown=cooldown,
        limits=limits,
        secrets=secrets,
        logger=logger,
    )
    register_version(registry, cooldown=cooldown)
    register_heal(registry, cooldown=cooldown, limits=limits, secrets=secrets, logger=logger, limit_registry=limit_registry)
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
        provider_call: Callable[[str], Awaitable[ProviderResponse]] = fallback_generate,
        bot_id: int | None = None,
    ) -> None:
        self.allowlist = allowlist
        self.limits = limits
        self.cooldown = cooldown
        self.registry = registry
        self.secrets = secrets
        self.logger = logger
        self.provider_call = provider_call
        self.bot_id = bot_id

    async def on_ready(self) -> None:
        self.logger.info("Agent pornit cu allowlist activ (canal + utilizator).")

    @asynccontextmanager
    async def _typing(self, channel):
        """Indicator typing rezistent la erori de permisiune/rețea (#141)."""
        indicator = channel.typing()
        try:
            await indicator.__aenter__()
        except Exception as exc:
            self.logger.warning(
                "Indicator typing indisponibil: %s", redact_exception(exc, self.secrets)
            )
            yield
            return
        try:
            yield
        finally:
            try:
                await indicator.__aexit__(None, None, None)
            except Exception as exc:
                self.logger.warning(
                    "Eroare la oprirea indicatorului typing: %s",
                    redact_exception(exc, self.secrets),
                )

    async def _send_replies(self, channel, replies) -> None:
        """Trimite răspunsuri paginate și redactate, rezistente la erori de send (#35, #135)."""
        for reply in replies:
            for chunk in split_for_discord(reply):
                try:
                    await channel.send(self.secrets.redact(chunk), allowed_mentions=_none_mentions(), suppress_embeds=True)
                except Exception as exc:
                    self.logger.error(
                        "Eroare la trimiterea răspunsului pe Discord: %s",
                        redact_exception(exc, self.secrets),
                    )

    async def on_message(self, message: discord.Message) -> None:
        # ── Guard unic la intrare: tot restul e ignorat silențios ──
        if not is_message_allowed(message, self.allowlist):
            return

        # ── #78: ignoră mesajele adresate explicit altui participant / rol ──
        bot_id = self.bot_id
        if bot_id is None:
            me = getattr(getattr(message, "guild", None), "me", None)
            bot_id = getattr(me, "id", None)
        if not is_addressed_to_bot(message, bot_id=bot_id):
            return

        content = message.content or ""

        # ── Mesaje goale / doar atașamente → mesaj politicos text-only ──
        if not content.strip():
            if message.attachments:
                if not self.cooldown.allow():
                    return
                await self._send_replies(
                    message.channel,
                    ("⚠️ Suportul e text-only: atașamentele nu sunt procesate.",),
                )
            return

        # ── Comenzi !help / !check / @bot !comandă (#203) ──
        # Discord trimite mențiunea ca "<@ID> !cmd" (sau "<@!ID>"), deci verificarea brută
        # startswith("!") trimitea comenzile la LLM, care halucina execuția. Eliminăm doar
        # mențiunea proprie a botului; is_addressed_to_bot a filtrat deja alt user / rol.
        command_content = content
        if isinstance(bot_id, int) and not isinstance(bot_id, bool) and bot_id > 0:
            command_content = command_content.replace(f"<@{bot_id}>", " ").replace(
                f"<@!{bot_id}>", " "
            )
        command_content = command_content.strip()

        if command_content.startswith("!"):
            parts = command_content[1:].split(None, 1)
            word = parts[0] if parts else ""
            cmd = self.registry.get(word.lower())
            if cmd is None:
                if not self.cooldown.allow():
                    return
                await self._send_replies(
                    message.channel,
                    (f"⚠️ Comandă necunoscută: `!{word}`. Folosește `!help`.",),
                )
                return
            async with self._typing(message.channel):
                token = HEAL_CHANNEL.set(message.channel)
                try:
                    reply = await cmd.handler(command_content)
                    if reply:
                        await self._send_replies(message.channel, (reply,))
                except Exception as exc:
                    self.logger.error("Eroare handler comandă: %s", redact_exception(exc, self.secrets))
                    await self._send_replies(message.channel, (friendly_error_message(),))
                finally:
                    HEAL_CHANNEL.reset(token)
            return

        # ── Mesaj obișnuit → provideri LLM prin dispecer, cu indicator typing ──
        try:
            async with self._typing(message.channel):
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
        except Exception as exc:
            self.logger.error("Eroare la procesarea mesajului: %s", redact_exception(exc, self.secrets))
            await self._send_replies(message.channel, (friendly_error_message(),))


def build_client(
    *,
    allowlist: Allowlist,
    limits: ResourceLimits,
    cooldown: Cooldown,
    registry: CommandRegistry,
    secrets: SecretRegistry,
    logger: logging.Logger,
    provider_call: Callable[[str], Awaitable[ProviderResponse]] = fallback_generate,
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

    async def on_ready() -> None:
        user = getattr(client, "user", None)
        handler.bot_id = getattr(user, "id", None)
        await handler.on_ready()

    client.event(on_ready)
    return client


def _handle_fatal(exc: BaseException) -> None:
    """Eroare fatală la pornire: log și stderr redactate, fără traceback brut."""
    message = redact_exception(exc, secrets)
    logger.error("Pornire eșuată: %s", message)
    print(f"❌ {message}", file=sys.stderr)


async def main() -> None:
    configure_safe_logging(secrets)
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
        # Închide clienții httpx partajați la oprirea serviciului.
        await close_clients()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        raise
    except BaseException as exc:
        _handle_fatal(exc)
        sys.exit(1)
