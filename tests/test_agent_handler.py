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
from security.allowlist import Allowlist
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

    async def send(self, content: str, allowed_mentions=None) -> None:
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

    async def send(self, content: str, allowed_mentions=None) -> None:
        self.attempts += 1
        if self.attempts == self.fail_at:
            raise self.error
        await super().send(content, allowed_mentions=allowed_mentions)


def make_message(
    content: str,
    *,
    channel_id: int = 1,
    user_id: int = 2,
    attachments: list | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        content=content,
        channel=FakeChannel(channel_id),
        author=SimpleNamespace(id=user_id, bot=False),
        guild=SimpleNamespace(id=99),
        attachments=attachments or [],
    )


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

    def _handler(self, registry: CommandRegistry | None = None) -> AgentHandler:
        return AgentHandler(
            allowlist=self.allowlist,
            limits=self.limits,
            cooldown=self.cooldown,
            registry=registry or self.registry,
            secrets=self.secrets,
            logger=self.logger,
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

    async def test_empty_message_with_attachment_is_text_only(self) -> None:
        handler = self._handler()
        message = make_message("", attachments=[SimpleNamespace()])

        await handler.on_message(message)
        self.assertEqual(len(message.channel.sent), 1)
        self.assertIn("text-only", message.channel.sent[0])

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


if __name__ == "__main__":
    unittest.main()