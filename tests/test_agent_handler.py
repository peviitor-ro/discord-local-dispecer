"""Teste pentru logica de mesaje a agentului, fără client Discord real (#26)."""

from __future__ import annotations

import importlib.util
import io
import logging
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

_SPEC = importlib.util.spec_from_file_location(
    "discord_agent", Path(__file__).resolve().parents[1] / "discord-agent.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_discord_agent = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_discord_agent)
AgentHandler = _discord_agent.AgentHandler
from commands.registry import Command, CommandRegistry
from providers.groq import ProviderResponse
from security.allowlist import Allowlist, is_addressed_to_bot
from security.redaction import REDACTED, SecretRegistry, friendly_error_message
from security.resource_guards import (
    Cooldown,
    RATE_LIMIT_MESSAGE,
    ResourceLimits,
)

FAKE_KEY = "gsk_FAKEKEY123456789012345678901234567890"


class FakeChannel:
    def __init__(self, channel_id: int = 1) -> None:
        self.id = channel_id
        self.type = SimpleNamespace(name="text")
        self.sent: list[str] = []

    async def send(self, content: str, allowed_mentions=None, suppress_embeds: bool = False) -> None:
        self.sent.append(content)

    @asynccontextmanager
    async def typing(self):
        yield


class FlakyChannel(FakeChannel):
    def __init__(self, fail_at: int, error: Exception) -> None:
        super().__init__()
        self.fail_at = fail_at
        self.error = error
        self.attempts = 0

    async def send(self, content: str, allowed_mentions=None, suppress_embeds: bool = False) -> None:
        self.attempts += 1
        if self.attempts == self.fail_at:
            raise self.error
        await super().send(content, allowed_mentions=allowed_mentions, suppress_embeds=suppress_embeds)


class FailingTypingChannel(FakeChannel):
    """#141: discord.py ridică HTTPException la intrarea în channel.typing()."""

    @asynccontextmanager
    async def typing(self):
        raise RuntimeError(f"fără permisiune {FAKE_KEY}")
        yield  # pragma: no cover


def make_message(
    content: str,
    *,
    channel_id: int = 1,
    user_id: int = 2,
    attachments: list | None = None,
    mentions: object | None = None,
    **extra,
) -> SimpleNamespace:
    message = SimpleNamespace(
        content=content,
        channel=FakeChannel(channel_id),
        author=SimpleNamespace(id=user_id, bot=False),
        guild=SimpleNamespace(id=99),
        attachments=attachments or [],
        mentions=mentions,
    )
    for key, value in extra.items():
        setattr(message, key, value)
    return message


def mentions(users=(), roles=(), everyone: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        users=[SimpleNamespace(id=uid) for uid in users],
        roles=[SimpleNamespace(id=rid) for rid in roles],
        everyone=everyone,
    )


def discord_mentions(
    users=(), roles=(), *, raw_users=None, raw_roles=None, everyone: bool = False
) -> dict[str, object]:
    """Atribute reale ``discord.Message`` (#83): liste de obiecte + raw_* din conținut."""
    return {
        "mentions": [SimpleNamespace(id=uid) for uid in users],
        "role_mentions": [SimpleNamespace(id=rid) for rid in roles],
        "raw_mentions": list(users if raw_users is None else raw_users),
        "raw_role_mentions": list(roles if raw_roles is None else raw_roles),
        "mention_everyone": everyone,
    }


class AgentHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.stream = io.StringIO()
        self.stream_handler = logging.StreamHandler(self.stream)
        self.stream_handler.setLevel(logging.DEBUG)
        self.logger = logging.getLogger("test_agent_handler")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(self.stream_handler)

        self.cooldown = Cooldown(2.0)
        self.limits = ResourceLimits()
        self.secrets = SecretRegistry([FAKE_KEY])
        self.allowlist = Allowlist(channel_id=1, user_id=2)
        self.registry = CommandRegistry()

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    def _handler(
        self, registry: CommandRegistry | None = None, *, bot_id: int | None = None
    ) -> AgentHandler:
        return AgentHandler(
            allowlist=self.allowlist,
            limits=self.limits,
            cooldown=self.cooldown,
            registry=registry or self.registry,
            secrets=self.secrets,
            logger=self.logger,
            bot_id=bot_id,
        )

    async def test_disallowed_message_is_ignored_silently(self) -> None:
        handler = self._handler()
        message = make_message("salut", user_id=3)

        async def provider(content: str) -> ProviderResponse:
            raise AssertionError("provider nu ar trebui apelat")

        handler.provider_call = provider
        await handler.on_message(message)
        self.assertEqual(message.channel.sent, [])

    async def test_command_exception_sends_friendly_error_and_redacted_log(self) -> None:
        async def boom(content: str) -> str:
            raise RuntimeError(f"cheie {FAKE_KEY}")

        self.registry.register(Command(name="boom", handler=boom, description="boom"))
        handler = self._handler()
        message = make_message("!boom")

        await handler.on_message(message)
        self.assertEqual(message.channel.sent, [friendly_error_message()])
        self.assertIn(REDACTED, self.stream.getvalue())
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())

    async def test_unknown_command_sends_warning(self) -> None:
        handler = self._handler()
        message = make_message("!nu-exista")

        await handler.on_message(message)
        self.assertEqual(len(message.channel.sent), 1)
        self.assertIn("Comandă necunoscută", message.channel.sent[0])

    async def test_lone_exclamation_is_unknown_command_not_error(self) -> None:
        # #89: "!" gol nu trebuie să ridice IndexError / mesaj de eroare temporară.
        handler = self._handler()
        message = make_message("!")

        await handler.on_message(message)
        self.assertEqual(len(message.channel.sent), 1)
        self.assertIn("Comandă necunoscută", message.channel.sent[0])
        self.assertNotEqual(message.channel.sent[0], friendly_error_message())

    async def test_empty_message_with_attachment_is_text_only(self) -> None:
        handler = self._handler()
        message = make_message("", attachments=[SimpleNamespace()])

        await handler.on_message(message)
        self.assertEqual(len(message.channel.sent), 1)
        self.assertIn("text-only", message.channel.sent[0])

    async def test_empty_message_with_attachment_respects_cooldown(self) -> None:
        # #245: ramura text-only/atașamente nu trebuie să ocolească cooldown-ul.
        handler = self._handler()
        first = make_message("", attachments=[SimpleNamespace()])
        await handler.on_message(first)
        self.assertEqual(len(first.channel.sent), 1)
        self.assertIn("text-only", first.channel.sent[0])

        second = make_message("", attachments=[SimpleNamespace()])
        await handler.on_message(second)
        self.assertEqual(second.channel.sent, [])

    async def test_non_command_calls_provider_and_sends_replies(self) -> None:
        seen: list[str] = []

        async def provider(content: str) -> ProviderResponse:
            seen.append(content)
            return ProviderResponse(ok=True, text="Răspunsul providerului.")

        handler = self._handler()
        handler.provider_call = provider
        message = make_message("Ce faci?")

        await handler.on_message(message)
        self.assertEqual(seen, ["Ce faci?"])
        self.assertEqual(message.channel.sent, ["Răspunsul providerului."])

    async def test_non_command_cooldown_extend_blocks_next_message(self) -> None:
        calls: list[str] = []

        async def provider(content: str) -> ProviderResponse:
            calls.append(content)
            return ProviderResponse(ok=False, text="", error="429", status_code=429, retry_after=5.0)

        handler = self._handler()
        handler.provider_call = provider
        first = make_message("primul")
        await handler.on_message(first)
        self.assertEqual(calls, ["primul"])
        self.assertEqual(first.channel.sent, [RATE_LIMIT_MESSAGE])

        second = make_message("al doilea")
        await handler.on_message(second)
        self.assertEqual(calls, ["primul"])
        self.assertEqual(second.channel.sent, [])

    async def test_long_command_reply_is_paginated_for_discord(self) -> None:
        async def long_reply(content: str) -> str:
            return "x" * 8000

        self.registry.register(Command(name="lung", handler=long_reply, description="lung"))
        handler = self._handler()
        message = make_message("!lung")

        await handler.on_message(message)
        self.assertTrue(message.channel.sent)
        for chunk in message.channel.sent:
            self.assertLessEqual(len(chunk), 1900)
        self.assertIn("răspuns tăiat", message.channel.sent[-1])

    async def test_failed_send_does_not_drop_remaining_chunks_and_logs_redacted(self) -> None:
        async def provider(content: str) -> ProviderResponse:
            text = ("A" * 1800) + "\n" + ("B" * 1800) + "\n" + ("C" * 1800)
            return ProviderResponse(ok=True, text=text)

        handler = self._handler()
        handler.provider_call = provider
        message = make_message("răspuns lung")
        message.channel = FlakyChannel(2, RuntimeError(f"429 rate limit {FAKE_KEY}"))

        await handler.on_message(message)
        self.assertEqual(len(message.channel.sent), 2)
        self.assertIn("A", message.channel.sent[0])
        self.assertIn("C", message.channel.sent[1])
        self.assertIn(REDACTED, self.stream.getvalue())
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())
        self.assertNotIn("Traceback", self.stream.getvalue())

    async def test_command_reply_is_redacted_at_egress(self) -> None:
        # #135: garda unică de egres redactează și răspunsurile comenzilor.
        async def leaking_reply(content: str) -> str:
            return f"key={FAKE_KEY}"

        self.registry.register(Command(name="scurgeri", handler=leaking_reply, description="test"))
        handler = self._handler()
        message = make_message("!scurgeri")

        await handler.on_message(message)
        self.assertEqual(message.channel.sent, [f"key={REDACTED}"])

    async def test_help_repeated_messages_respect_cooldown(self) -> None:
        # #138: !help nu trece prin dispatch_message, dar e limitat de același cooldown.
        handler = self._handler()
        messages = [make_message("!help") for _ in range(5)]
        for message in messages:
            await handler.on_message(message)
        self.assertEqual(sum(len(message.channel.sent) for message in messages), 1)

    async def test_typing_failure_still_delivers_normal_reply(self) -> None:
        # #141: eșecul indicatorului typing nu abandonează mesajul permis.
        async def provider(content: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="răspuns livrat")

        handler = self._handler()
        handler.provider_call = provider
        message = make_message("salut")
        message.channel = FailingTypingChannel()

        await handler.on_message(message)
        self.assertEqual(message.channel.sent, ["răspuns livrat"])
        self.assertIn(REDACTED, self.stream.getvalue())
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())

    async def test_typing_failure_still_delivers_command_reply(self) -> None:
        async def help_reply(content: str) -> str:
            return "🤖 **Comenzi active:** !help"

        self.registry.register(Command(name="help", handler=help_reply, description="help"))
        handler = self._handler()
        message = make_message("!help")
        message.channel = FailingTypingChannel()

        await handler.on_message(message)
        self.assertEqual(message.channel.sent, ["🤖 **Comenzi active:** !help"])

    async def test_dispatch_exception_sends_friendly_error(self) -> None:
        async def broken_provider(content: str) -> ProviderResponse:
            raise RuntimeError(f"eroare neașteptată {FAKE_KEY}")

        handler = self._handler()
        handler.provider_call = broken_provider
        message = make_message("salut")

        await handler.on_message(message)
        self.assertEqual(message.channel.sent, [friendly_error_message()])
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())


class MentionFilterTests(unittest.IsolatedAsyncioTestCase):
    """#78: răspunde doar la @bot, @everyone/@here sau fără mențiuni."""

    BOT_ID = 999

    def setUp(self) -> None:
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_mention_filter")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))
        self.cooldown = Cooldown(2.0)
        self.registry = CommandRegistry()
        self.handler = AgentHandler(
            allowlist=Allowlist(channel_id=1, user_id=2),
            limits=ResourceLimits(),
            cooldown=self.cooldown,
            registry=self.registry,
            secrets=SecretRegistry([FAKE_KEY]),
            logger=self.logger,
            bot_id=self.BOT_ID,
        )

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    async def _run(self, content: str, mention_data: object) -> tuple[list[str], list[str]]:
        seen: list[str] = []

        async def provider(text: str) -> ProviderResponse:
            seen.append(text)
            return ProviderResponse(ok=True, text="răspuns")

        self.handler.provider_call = provider
        kwargs = mention_data if isinstance(mention_data, dict) else {"mentions": mention_data}
        message = make_message(content, **kwargs)
        await self.handler.on_message(message)
        return message.channel.sent, seen

    async def test_no_mentions_is_allowed(self) -> None:
        sent, seen = await self._run("salut", mentions())
        self.assertEqual(seen, ["salut"])
        self.assertEqual(sent, ["răspuns"])

    async def test_bot_mention_is_allowed(self) -> None:
        sent, seen = await self._run("<@999> salut", mentions(users=[self.BOT_ID]))
        self.assertEqual(seen, ["<@999> salut"])
        self.assertEqual(sent, ["răspuns"])

    async def test_everyone_and_here_are_allowed(self) -> None:
        for content in ("@everyone salut", "@here salut"):
            sent, seen = await self._run(content, mentions(everyone=True))
            self.assertEqual(seen, [content])
            self.assertEqual(sent, ["răspuns"])
            self.cooldown = Cooldown(2.0)
            self.handler.cooldown = self.cooldown

    async def test_other_user_mention_is_ignored(self) -> None:
        sent, seen = await self._run("<@777> salut", mentions(users=[777]))
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])
        # Cooldown-ul nu a fost consumat: un mesaj permis imediat după trece.
        sent2, seen2 = await self._run("salut", mentions())
        self.assertEqual(seen2, ["salut"])
        self.assertEqual(sent2, ["răspuns"])

    async def test_other_user_mention_wins_over_bot_and_everyone(self) -> None:
        for content, data in (
            ("<@999> <@777> salut", mentions(users=[self.BOT_ID, 777], everyone=True)),
            ("@everyone <@777> salut", mentions(users=[777], everyone=True)),
        ):
            sent, seen = await self._run(content, data)
            self.assertEqual(sent, [])
            self.assertEqual(seen, [])

    async def test_role_mention_is_ignored(self) -> None:
        role_id = 1585298852540325920
        sent, seen = await self._run(
            f"Hey <@&{role_id}> cum rezolvăm X?", mentions(roles=[role_id])
        )
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])

    async def test_role_mention_wins_over_bot(self) -> None:
        sent, seen = await self._run(
            "<@999> <@&1585298852540325920> salut",
            mentions(users=[self.BOT_ID], roles=[1585298852540325920]),
        )
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])

    async def test_command_with_other_mention_is_ignored(self) -> None:
        called = False

        async def cmd_handler(content: str) -> str:
            nonlocal called
            called = True
            return "!help"

        self.registry.register(Command(name="help", handler=cmd_handler, description="help"))
        sent, seen = await self._run("<@777> !help", mentions(users=[777]))
        self.assertFalse(called)
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])

    def test_pure_helper_handles_missing_mentions(self) -> None:
        self.assertTrue(is_addressed_to_bot(SimpleNamespace(), bot_id=self.BOT_ID))
        self.assertFalse(
            is_addressed_to_bot(
                make_message("x", mentions=mentions(roles=[42])), bot_id=self.BOT_ID
            )
        )

    async def test_real_discord_other_user_mention_is_ignored(self) -> None:
        sent, seen = await self._run("<@777> salut", discord_mentions(users=[777]))
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])
        # Cooldown-ul nu a fost consumat.
        sent2, seen2 = await self._run("salut", discord_mentions())
        self.assertEqual(seen2, ["salut"])
        self.assertEqual(sent2, ["răspuns"])

    async def test_real_discord_role_mention_is_ignored(self) -> None:
        role_id = 1585298852540325920
        sent, seen = await self._run(
            f"Hey <@&{role_id}>", discord_mentions(roles=[role_id])
        )
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])

    async def test_real_discord_uncached_role_in_raw_mentions_is_ignored(self) -> None:
        # Role-ul nu e în cache-ul guild-ului: doar raw_role_mentions îl conține (#83).
        sent, seen = await self._run(
            "Hey <@&1585298852540325920>",
            discord_mentions(raw_roles=[1585298852540325920]),
        )
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])

    async def test_real_discord_allowed_cases_and_priority(self) -> None:
        sent, seen = await self._run("<@999> salut", discord_mentions(users=[self.BOT_ID]))
        self.assertEqual(seen, ["<@999> salut"])
        self.assertEqual(sent, ["răspuns"])
        self.cooldown = Cooldown(2.0)
        self.handler.cooldown = self.cooldown

        sent, seen = await self._run("@everyone salut", discord_mentions(everyone=True))
        self.assertEqual(seen, ["@everyone salut"])
        self.assertEqual(sent, ["răspuns"])
        self.cooldown = Cooldown(2.0)
        self.handler.cooldown = self.cooldown

        sent, seen = await self._run(
            "<@999> <@777> salut",
            discord_mentions(users=[self.BOT_ID, 777], everyone=True),
        )
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])

    async def test_bot_mention_before_check_runs_handler_not_llm(self) -> None:
        # #203: @bot !check (cu sau fără spațiu / nickname) rulează handlerul, nu LLM-ul.
        received: list[str] = []

        async def check_handler(content: str) -> str:
            received.append(content)
            return "✅ RAPORT REAL !check"

        self.registry.register(Command(name="check", handler=check_handler, description="check"))
        variants = [
            ("<@999> !check", discord_mentions(users=[self.BOT_ID])),
            ("<@!999> !check", discord_mentions(users=[self.BOT_ID])),
            ("<@999>!check", discord_mentions(users=[self.BOT_ID])),
            ("<@999>\n!check", discord_mentions(users=[self.BOT_ID])),
            ("<@999> !check", mentions(users=[self.BOT_ID])),
            ("<@999> !check <@999>", discord_mentions(users=[self.BOT_ID])),
        ]
        for content, mdata in variants:
            with self.subTest(content=content, real=isinstance(mdata, dict)):
                self.cooldown = Cooldown(0)
                self.handler.cooldown = self.cooldown
                sent, seen = await self._run(content, mdata)
                self.assertEqual(sent, ["✅ RAPORT REAL !check"])
                self.assertEqual(seen, [])
        self.assertEqual(received, ["!check"] * len(variants))

    async def test_bot_mention_before_help_and_args_passes_clean_command(self) -> None:
        help_received: list[str] = []
        task_received: list[str] = []

        async def help_handler(content: str) -> str:
            help_received.append(content)
            return "🤖 HELP REAL"

        async def task_handler(content: str) -> str:
            task_received.append(content)
            return "ok task"

        self.registry.register(Command(name="help", handler=help_handler, description="help"))
        self.registry.register(Command(name="task", handler=task_handler, description="task"))
        self.cooldown = Cooldown(0)
        self.handler.cooldown = self.cooldown

        sent, seen = await self._run("<@999> !help", discord_mentions(users=[self.BOT_ID]))
        self.assertEqual((sent, seen, help_received), (["🤖 HELP REAL"], [], ["!help"]))

        sent, seen = await self._run(
            "<@999> !task verifică logurile <@999>", discord_mentions(users=[self.BOT_ID])
        )
        self.assertEqual(sent, ["ok task"])
        self.assertEqual(seen, [])
        self.assertEqual(task_received, ["!task verifică logurile"])

    async def test_bot_mention_before_unknown_command_warns_with_cooldown(self) -> None:
        self.cooldown = Cooldown(60.0)
        self.handler.cooldown = self.cooldown
        sent, seen = await self._run("<@999> !nu-exista", discord_mentions(users=[self.BOT_ID]))
        self.assertEqual(len(sent), 1)
        self.assertIn("Comandă necunoscută: `!nu-exista`", sent[0])
        self.assertEqual(seen, [])
        # A doua comandă necunoscută în fereastra de cooldown e ignorată.
        sent2, seen2 = await self._run("<@999> !altul", discord_mentions(users=[self.BOT_ID]))
        self.assertEqual((sent2, seen2), ([], []))

        self.cooldown = Cooldown(60.0)
        self.handler.cooldown = self.cooldown
        lone_sent, lone_seen = await self._run("<@999> !", discord_mentions(users=[self.BOT_ID]))
        self.assertEqual(len(lone_sent), 1)
        self.assertIn("Comandă necunoscută", lone_sent[0])
        self.assertEqual(lone_seen, [])

    async def test_guild_me_fallback_resolves_mention_commands_without_bot_id(self) -> None:
        self.handler.bot_id = None
        self.cooldown = Cooldown(0)
        self.handler.cooldown = self.cooldown
        received: list[str] = []

        async def check_handler(content: str) -> str:
            received.append(content)
            return "ok"

        self.registry.register(Command(name="check", handler=check_handler, description="check"))
        message = make_message("<@999> !check", **discord_mentions(users=[self.BOT_ID]))
        message.guild.me = SimpleNamespace(id=self.BOT_ID)
        await self.handler.on_message(message)
        self.assertEqual(message.channel.sent, ["ok"])
        self.assertEqual(received, ["!check"])

    async def test_mention_prefixed_command_ignored_for_other_user_or_role(self) -> None:
        called: list[str] = []

        async def check_handler(content: str) -> str:
            called.append(content)
            return "nu trebuia"

        self.registry.register(Command(name="check", handler=check_handler, description="check"))
        role_id = 1585298852540325920
        for content, mdata in (
            ("<@999> <@777> !check", discord_mentions(users=[self.BOT_ID, 777])),
            ("<@999> <@&1585298852540325920> !check", discord_mentions(users=[self.BOT_ID], roles=[role_id])),
            ("<@777> !check", discord_mentions(users=[777])),
        ):
            with self.subTest(content=content):
                sent, seen = await self._run(content, mdata)
                self.assertEqual((sent, seen), ([], []))
        self.assertEqual(called, [])
        # Cooldown-ul nu a fost consumat: o comandă permisă imediat după trece.
        sent_ok, seen_ok = await self._run("!check", discord_mentions())
        self.assertEqual(sent_ok, ["nu trebuia"])
        self.assertEqual(seen_ok, [])
        self.assertEqual(called, ["!check"])


if __name__ == "__main__":
    unittest.main()