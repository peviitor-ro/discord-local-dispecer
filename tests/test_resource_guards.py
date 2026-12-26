"""Teste unitare pentru gărzile de resurse (#3). Fără rețea sau secrete reale."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from security.resource_guards import (
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_TIMEOUT_SECONDS,
    RATE_LIMIT_MESSAGE,
    TIMEOUT_MESSAGE,
    TRUNCATION_NOTICE,
    MAX_BACKOFF_SECONDS,
    Cooldown,
    ResourceLimits,
    extract_retry_after,
    extract_status_code,
    is_timeout_exception,
    safe_error_message,
    truncate_input,
)


class ResourceGuardsTests(unittest.TestCase):
    def test_cooldown_uses_monotonic_clock(self) -> None:
        now = 100.0
        cooldown = Cooldown(2.0, clock=lambda: now)
        self.assertTrue(cooldown.allow())
        now += 1.9
        self.assertFalse(cooldown.allow())
        now += 0.2
        self.assertTrue(cooldown.allow())

    def test_cooldown_zero_disables_throttling(self) -> None:
        cooldown = Cooldown(0.0, clock=lambda: 10.0)
        self.assertTrue(cooldown.allow())
        self.assertTrue(cooldown.allow())

    def test_cooldown_extend_is_bounded(self) -> None:
        now = 10.0
        cooldown = Cooldown(2.0, clock=lambda: now)
        self.assertTrue(cooldown.allow())
        cooldown.extend(999.0)  # retry-after excesiv, limitat la MAX_BACKOFF_SECONDS
        now += 3.0
        self.assertFalse(cooldown.allow())

    def test_cooldown_extend_starts_from_now_immediately(self) -> None:
        now = 10.0
        cooldown = Cooldown(2.0, clock=lambda: now)
        self.assertTrue(cooldown.allow())
        cooldown.extend(5.0)
        self.assertEqual(cooldown._last_allowed, 15.0)
        now += 4.9
        self.assertFalse(cooldown.allow())
        now = 17.0  # 15s + cooldown de bază de 2s
        self.assertTrue(cooldown.allow())

    def test_cooldown_extend_after_slow_429_blocks_from_response_time(self) -> None:
        """Regresiune #36: retry-after primit după > retry_after trebuie să blocheze de la acum."""
        now = 10.0
        cooldown = Cooldown(0.0, clock=lambda: now)
        self.assertTrue(cooldown.allow())
        # Cererea a durat 20s (ex. timeout/429 tratat lent), deci cooldown-ul de bază expirase.
        now += 20.0
        cooldown.extend(5.0)
        # La t=30 trebuie blocat încă 5s, nu ignorat (vechiul calcul dădea _last_allowed=15).
        self.assertEqual(cooldown._last_allowed, 35.0)
        self.assertFalse(cooldown.allow())
        now += 4.9
        self.assertFalse(cooldown.allow())
        now = 35.0
        self.assertTrue(cooldown.allow())

    def test_cooldown_extend_clamps_to_max_backoff_from_now(self) -> None:
        now = 10.0
        cooldown = Cooldown(0.0, clock=lambda: now)
        cooldown.extend(999.0)
        self.assertEqual(cooldown._last_allowed, now + MAX_BACKOFF_SECONDS)
        now += MAX_BACKOFF_SECONDS - 0.1
        self.assertFalse(cooldown.allow())
        now += 1.0
        self.assertTrue(cooldown.allow())

    def test_cooldown_extend_non_positive_is_noop(self) -> None:
        now = 10.0
        cooldown = Cooldown(2.0, clock=lambda: now)
        cooldown.extend(0.0)
        cooldown.extend(-5.0)
        self.assertIsNone(cooldown._last_allowed)
        self.assertTrue(cooldown.allow())
        now += 2.0
        cooldown.extend(-1.0)
        cooldown.extend(0.0)
        self.assertEqual(cooldown._last_allowed, 10.0)
        now += 0.1
        self.assertTrue(cooldown.allow())

    def test_cooldown_extend_uses_injected_clock_and_accumulates(self) -> None:
        now = 10.0
        cooldown = Cooldown(0.0, clock=lambda: now)
        cooldown.extend(5.0)
        self.assertEqual(cooldown._last_allowed, 15.0)
        now += 0.2
        cooldown.extend(4.0)  # extensie secundară nu scurtează backoff-ul deja activ
        self.assertEqual(cooldown._last_allowed, 19.0)
        now = 18.9
        self.assertFalse(cooldown.allow())
        now = 19.0
        self.assertTrue(cooldown.allow())

    def test_truncate_input(self) -> None:
        self.assertEqual(truncate_input("salut", 10), ("salut", False))
        self.assertEqual(truncate_input("abcdefghij", 4), ("abcd", True))
        self.assertEqual(truncate_input("abc", 0), ("a", True))

    def test_resource_limits_from_env_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            limits = ResourceLimits.from_env(tmp_path / ".env", tmp_path / "groq.env")
            self.assertEqual(limits.cooldown_seconds, DEFAULT_COOLDOWN_SECONDS)
            self.assertEqual(limits.max_input_chars, DEFAULT_MAX_INPUT_CHARS)
            self.assertEqual(limits.timeout_seconds, DEFAULT_TIMEOUT_SECONDS)

    def test_resource_limits_from_env_custom_and_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            main_env = Path(tmp) / ".env"
            groq_env = Path(tmp) / "groq.env"
            main_env.write_text("COOLDOWN_SECONDS=5.5\n", encoding="utf-8")
            groq_env.write_text("MAX_INPUT_CHARS=4000\nTIMEOUT_SECONDS=12\n", encoding="utf-8")
            limits = ResourceLimits.from_env(main_env, groq_env)
            self.assertEqual(limits.cooldown_seconds, 5.5)
            self.assertEqual(limits.max_input_chars, 4000)
            self.assertEqual(limits.timeout_seconds, 12.0)

            main_env.write_text("COOLDOWN_SECONDS=invalid\n", encoding="utf-8")
            groq_env.write_text("MAX_INPUT_CHARS=0\nTIMEOUT_SECONDS=-3\n", encoding="utf-8")
            fallback = ResourceLimits.from_env(main_env, groq_env)
            self.assertEqual(fallback.cooldown_seconds, DEFAULT_COOLDOWN_SECONDS)
            self.assertEqual(fallback.max_input_chars, DEFAULT_MAX_INPUT_CHARS)
            self.assertEqual(fallback.timeout_seconds, DEFAULT_TIMEOUT_SECONDS)

    def test_timeout_detection(self) -> None:
        class httpx_TimeoutException(Exception):
            pass

        self.assertTrue(is_timeout_exception(TimeoutError()))
        self.assertTrue(is_timeout_exception(asyncio.TimeoutError()))
        self.assertTrue(is_timeout_exception(httpx_TimeoutException("deadline")))
        self.assertFalse(is_timeout_exception(RuntimeError("altceva")))

    def test_extract_status_code_and_retry_after(self) -> None:
        exc = SimpleNamespace(
            response=SimpleNamespace(status_code=429, headers={"retry-after": "7"})
        )
        self.assertEqual(extract_status_code(exc), 429)
        self.assertEqual(extract_retry_after(exc), 7.0)
        # Acceptă direct și un obiect response (httpx.Response etc.).
        response = SimpleNamespace(status_code=429, headers={"retry-after": "3"})
        self.assertEqual(extract_status_code(response), 429)
        self.assertEqual(extract_retry_after(response), 3.0)
        self.assertIsNone(extract_retry_after(SimpleNamespace(response=None)))
        self.assertIsNone(extract_retry_after(SimpleNamespace(response=SimpleNamespace(headers={}))))

    def test_safe_error_messages_are_friendly_and_secret_free(self) -> None:
        self.assertEqual(safe_error_message(TimeoutError(), status_code=None), TIMEOUT_MESSAGE)
        self.assertEqual(safe_error_message(RuntimeError("x"), status_code=429), RATE_LIMIT_MESSAGE)
        generic = safe_error_message(RuntimeError("gsk_FAKEKEY123456789012345678901234567890"))
        for message in (generic, TIMEOUT_MESSAGE, RATE_LIMIT_MESSAGE, TRUNCATION_NOTICE.format(max_chars=8000)):
            self.assertNotIn("gsk_", message)
            self.assertNotIn("Traceback", message)
        self.assertIn("8000", TRUNCATION_NOTICE.format(max_chars=8000))


if __name__ == "__main__":
    unittest.main()
