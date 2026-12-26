"""Teste pentru legătura agent ↔ provider Groq (#4). Fără rețea sau secrete reale."""

from __future__ import annotations

import io
import logging
import unittest
from types import SimpleNamespace

from commands.dispatch import (
    DISCORD_MAX_CHARS,
    MAX_REPLY_CHUNKS,
    TRUNCATED_REPLY_NOTICE,
    dispatch_message,
    split_for_discord,
)
from providers.groq import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse
from security.redaction import REDACTED, SecretRegistry, friendly_error_message
from security.resource_guards import (
    RATE_LIMIT_MESSAGE,
    TIMEOUT_MESSAGE,
    TRUNCATION_NOTICE,
    Cooldown,
)

FAKE_KEY = "gsk_FAKEKEY123456789012345678901234567890"
FAKE_TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAA.BBBBBB.CCCCCCCCCCCCCCCCCCCCCCCCCCC"


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


class MessageDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.cooldown = Cooldown(2.0, clock=self.clock)
        self.secrets = SecretRegistry([FAKE_KEY, FAKE_TOKEN])
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_message_dispatch")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    async def _dispatch(self, content: str, provider_call, *, max_input_chars: int = 8000):
        return await dispatch_message(
            content,
            provider_call=provider_call,
            cooldown=self.cooldown,
            max_input_chars=max_input_chars,
            secrets=self.secrets,
            logger=self.logger,
        )

    async def test_happy_path_returns_provider_text(self) -> None:
        seen: list[str] = []

        async def provider(content: str) -> ProviderResponse:
            seen.append(content)
            return ProviderResponse(ok=True, text="Salut! Sunt dispecerul tău.")

        result = await self._dispatch("Ce faci?", provider)
        self.assertEqual(seen, ["Ce faci?"])
        self.assertEqual(result.replies, ("Salut! Sunt dispecerul tău.",))
        self.assertIsNone(result.cooldown_extend)
        self.assertEqual(self.stream.getvalue(), "")

    async def test_cooldown_blocks_second_call_without_provider_request(self) -> None:
        calls = 0

        async def provider(content: str) -> ProviderResponse:
            nonlocal calls
            calls += 1
            return ProviderResponse(ok=True, text="ok")

        first = await self._dispatch("primul", provider)
        second = await self._dispatch("al doilea", provider)
        self.assertEqual(first.replies, ("ok",))
        self.assertEqual(second.replies, ())
        self.assertEqual(calls, 1)

        self.clock.now += 2.0
        third = await self._dispatch("al treilea", provider)
        self.assertEqual(third.replies, ("ok",))
        self.assertEqual(calls, 2)

    async def test_long_input_is_truncated_with_notice(self) -> None:
        seen: list[str] = []

        async def provider(content: str) -> ProviderResponse:
            seen.append(content)
            return ProviderResponse(ok=True, text="ok")

        result = await self._dispatch("x" * 50, provider, max_input_chars=10)
        self.assertEqual(seen, ["x" * 10])
        self.assertEqual(result.replies, (TRUNCATION_NOTICE.format(max_chars=10), "ok"))

    async def test_rate_limit_extends_cooldown_and_returns_friendly_message(self) -> None:
        async def provider(content: str) -> ProviderResponse:
            return ProviderResponse(ok=False, text="", error=RATE_LIMIT_MESSAGE, status_code=429, retry_after=5.0)

        result = await self._dispatch("mesaj", provider)
        self.assertEqual(result.replies, (RATE_LIMIT_MESSAGE,))
        self.assertEqual(result.cooldown_extend, 5.0)

        # Aplicarea extensiei din agent blochează următorul mesaj.
        if result.cooldown_extend is not None:
            self.cooldown.extend(result.cooldown_extend)
        self.clock.now += 3.0
        blocked = await self._dispatch("după 429", provider)
        self.assertEqual(blocked.replies, ())

    async def test_timeout_and_not_configured_use_friendly_messages(self) -> None:
        async def timeout_provider(content: str) -> ProviderResponse:
            return ProviderResponse(ok=False, text="", error=TIMEOUT_MESSAGE)

        async def missing_key_provider(content: str) -> ProviderResponse:
            return ProviderResponse(ok=False, text="", error=PROVIDER_NOT_CONFIGURED_MESSAGE)

        self.assertEqual((await self._dispatch("a", timeout_provider)).replies, (TIMEOUT_MESSAGE,))
        self.clock.now += 10.0
        self.assertEqual(
            (await self._dispatch("b", missing_key_provider)).replies,
            (PROVIDER_NOT_CONFIGURED_MESSAGE,),
        )

    async def test_raw_provider_error_is_never_forwarded_to_discord(self) -> None:
        async def leaky_provider(content: str) -> ProviderResponse:
            return ProviderResponse(ok=False, text="", error=f"HTTP 502 intern cu {FAKE_KEY} / stack trace")

        result = await self._dispatch("test", leaky_provider)
        self.assertEqual(result.replies, (friendly_error_message(),))
        for secret in (FAKE_KEY, "stack trace", "HTTP 502"):
            self.assertNotIn(secret, result.replies[0])
        # Logul local e redactat.
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())
        self.assertIn(REDACTED, self.stream.getvalue())

    async def test_provider_exception_is_redacted_and_retry_after_applied(self) -> None:
        response = SimpleNamespace(status_code=429, headers={"retry-after": "4"})

        async def broken_provider(content: str):
            raise RuntimeError(f"conexiune eșuată cu {FAKE_TOKEN} / {FAKE_KEY}") from None

        # Extragem retry-after și din excepție (simulează httpx.HTTPStatusError).
        from security.resource_guards import extract_retry_after

        class RateLimitError(RuntimeError):
            def __init__(self, message: str, response_obj) -> None:
                super().__init__(message)
                self.response = response_obj

        async def rate_limit_exception(content: str):
            raise RateLimitError(f"429 cu {FAKE_KEY}", response)

        result = await self._dispatch("test", broken_provider)
        self.assertEqual(result.replies, (friendly_error_message(),))
        self.assertNotIn(FAKE_TOKEN, self.stream.getvalue())
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())
        self.assertIn(REDACTED, self.stream.getvalue())

        self.cooldown = Cooldown(2.0, clock=self.clock)
        retry = await self._dispatch("test 429", rate_limit_exception)
        self.assertEqual(retry.replies, (RATE_LIMIT_MESSAGE,))
        self.assertEqual(retry.cooldown_extend, extract_retry_after(RateLimitError("x", response)))
        self.assertEqual(retry.cooldown_extend, 4.0)

    async def test_llm_output_is_redacted_and_split_for_discord(self) -> None:
        secret_answer = f"Răspuns cu cheie {FAKE_KEY} și token {FAKE_TOKEN}"

        async def provider(content: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text=secret_answer)

        result = await self._dispatch("test", provider)
        joined = "\n".join(result.replies)
        self.assertNotIn(FAKE_KEY, joined)
        self.assertNotIn(FAKE_TOKEN, joined)
        self.assertIn(REDACTED, joined)

    async def test_empty_ok_text_falls_back_to_friendly_message(self) -> None:
        async def provider(content: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="   ")

        result = await self._dispatch("test", provider)
        self.assertEqual(result.replies, (friendly_error_message(),))

    def test_split_for_discord_respects_limits_and_marks_truncation(self) -> None:
        long_text = "a" * (DISCORD_MAX_CHARS * MAX_REPLY_CHUNKS + 500)
        chunks = split_for_discord(long_text)
        self.assertEqual(len(chunks), MAX_REPLY_CHUNKS)
        self.assertTrue(all(len(chunk) <= DISCORD_MAX_CHARS for chunk in chunks))
        self.assertIn(TRUNCATED_REPLY_NOTICE, chunks[-1])

        multiline = ("linie scurtă\n" * 500) + "final"
        chunks = split_for_discord(multiline, max_chars=200, max_chunks=2)
        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(len(chunk) <= 200 for chunk in chunks))
        self.assertIn(TRUNCATED_REPLY_NOTICE, chunks[-1])


if __name__ == "__main__":
    unittest.main()
