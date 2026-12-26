"""Teste unitare pentru redactarea secretelor (#2). Fără secrete reale."""

from __future__ import annotations

import io
import logging
import tempfile
import unittest
from pathlib import Path

from security.redaction import (
    REDACTED,
    SecretRedactionFilter,
    SecretRegistry,
    friendly_error_message,
    redact_exception,
)

TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAA.BBBBBB.CCCCCCCCCCCCCCCCCCCCCCCCCCC"
GROQ_KEY = "gsk_FAKEKEY123456789012345678901234567890"


class BrokenStrError(Exception):
    def __str__(self) -> str:
        raise RuntimeError("str() a eșuat")


class RedactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = SecretRegistry([TOKEN, GROQ_KEY])

    def test_exact_secrets_are_redacted(self) -> None:
        text = f"Authorization: Bearer {GROQ_KEY} | discord={TOKEN}"
        result = self.registry.redact(text)
        self.assertEqual(result, f"Authorization: Bearer {REDACTED} | discord={REDACTED}")
        self.assertNotIn(TOKEN, result)
        self.assertNotIn(GROQ_KEY, result)

    def test_short_exact_secrets_are_redacted(self) -> None:
        registry = SecretRegistry(["abc"])
        self.assertEqual(registry.redact("val=abc!"), f"val={REDACTED}!")

    def test_regex_patterns_work_even_for_unknown_secrets(self) -> None:
        other_token = "ZZZZZZZZZZZZZZZZZZZZZZZZZZ.YYYYYY.XXXXXXXXXXXXXXXXXXXXXXXXXXX"
        other_key = "gsk_0123456789abcdefghijklmnopqrstuvwxyz"
        result = SecretRegistry().redact(f"{other_token} {other_key}")
        self.assertEqual(result, f"{REDACTED} {REDACTED}")

    def test_registry_loads_from_env_files_without_logging_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            main_env = Path(tmp) / ".env"
            groq_env = Path(tmp) / "groq.env"
            main_env.write_text(f'DISCORD_TOKEN="{TOKEN}"\nDISCORD_CHANNEL_ID=123\n', encoding="utf-8")
            groq_env.write_text(f"GROQ_API_KEY={GROQ_KEY}\n", encoding="utf-8")
            registry = SecretRegistry.from_env(main_env, groq_env)
            self.assertEqual(registry.redact(TOKEN), REDACTED)
            self.assertEqual(registry.redact(GROQ_KEY), REDACTED)
            self.assertEqual(registry.redact("123"), "123")

    def test_logging_filter_redacts_message_args_and_traceback(self) -> None:
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(SecretRedactionFilter(self.registry))
        logger = logging.getLogger("test_redaction_isolated")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        logger.handlers.clear()
        logger.addHandler(handler)

        logger.error("Eroare cu token %s și cheie %s", TOKEN, GROQ_KEY)
        try:
            raise RuntimeError(f"httpx connect failed: https://api.groq.com/{GROQ_KEY}")
        except RuntimeError as exc:
            logger.exception("Eroare de rețea: %s", exc)

        output = stream.getvalue()
        self.assertNotIn(TOKEN, output)
        self.assertNotIn(GROQ_KEY, output)
        self.assertIn(REDACTED, output)

    def test_redact_exception_hides_secrets_in_network_error(self) -> None:
        exc = RuntimeError(
            f"httpx POST https://api.groq.com/openai/v1/chat failed: "
            f"Authorization: Bearer {GROQ_KEY}; discord={TOKEN}"
        )
        safe = redact_exception(exc, self.registry)
        self.assertNotIn(TOKEN, safe)
        self.assertNotIn(GROQ_KEY, safe)
        self.assertEqual(safe.count(REDACTED), 2)
        self.assertNotIn("Traceback", safe)

    def test_redact_exception_falls_back_when_str_fails(self) -> None:
        self.assertEqual(redact_exception(BrokenStrError(), self.registry), "BrokenStrError")

    def test_configure_safe_logging_covers_new_third_party_handlers(self) -> None:
        from security.redaction import configure_safe_logging

        factory_backup = logging.getLogRecordFactory()
        root = logging.getLogger()
        root_level = root.level
        root_filters = list(root.filters)
        try:
            configure_safe_logging(self.registry)

            # Handler adăugat DUPĂ configurare (simulează o librărie terță).
            stream = io.StringIO()
            handler = logging.StreamHandler(stream)
            third_party = logging.getLogger("httpx.simulated_late_handler")
            third_party.setLevel(logging.DEBUG)
            third_party.propagate = False
            third_party.handlers.clear()
            third_party.addHandler(handler)

            third_party.error(
                "request %(url)s headers=%(headers)s",
                {"url": f"https://api.groq.com/?key={GROQ_KEY}", "headers": {"Authorization": TOKEN}},
            )
            try:
                raise RuntimeError(f"aiohttp failed with {GROQ_KEY} and {TOKEN}")
            except RuntimeError as exc:
                third_party.exception("network error: %s", exc)

            output = stream.getvalue()
            self.assertNotIn(TOKEN, output)
            self.assertNotIn(GROQ_KEY, output)
            self.assertIn(REDACTED, output)
        finally:
            logging.setLogRecordFactory(factory_backup)
            root.setLevel(root_level)
            root.filters[:] = root_filters

    def test_reconfiguring_safe_logging_updates_active_registry(self) -> None:
        from security.redaction import configure_safe_logging

        factory_backup = logging.getLogRecordFactory()
        root = logging.getLogger()
        root_level = root.level
        root_filters = list(root.filters)
        first_secret, second_secret = "SECRET_ONE_123456", "SECRET_TWO_654321"
        try:
            configure_safe_logging(SecretRegistry([first_secret]))
            configure_safe_logging(SecretRegistry([second_secret]))

            stream = io.StringIO()
            logger = logging.getLogger("test_redaction_reconfigure")
            logger.setLevel(logging.DEBUG)
            logger.propagate = False
            logger.handlers.clear()
            logger.addHandler(logging.StreamHandler(stream))
            logger.error("values: %s %s", first_secret, second_secret)

            output = stream.getvalue()
            self.assertIn(first_secret, output)
            self.assertNotIn(second_secret, output)
            self.assertIn(REDACTED, output)
        finally:
            logging.setLogRecordFactory(factory_backup)
            root.setLevel(root_level)
            root.filters[:] = root_filters

    def test_simulated_network_error_keeps_log_and_discord_reply_clean(self) -> None:
        exc = RuntimeError(f"Groq API timeout for key {GROQ_KEY} / bot {TOKEN}")
        logged = redact_exception(exc, self.registry)
        reply = friendly_error_message()
        for text in (logged, reply):
            self.assertNotIn(TOKEN, text)
            self.assertNotIn(GROQ_KEY, text)
            self.assertNotIn("Traceback", text)

    def test_friendly_error_message_has_no_traceback_or_secrets(self) -> None:
        message = friendly_error_message()
        self.assertNotIn("Traceback", message)
        self.assertNotIn(TOKEN, message)
        self.assertNotIn(GROQ_KEY, message)
        self.assertIn("eroare", message.lower())


if __name__ == "__main__":
    unittest.main()
