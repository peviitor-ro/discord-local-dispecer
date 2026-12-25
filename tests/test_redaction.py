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
)

TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAA.BBBBBB.CCCCCCCCCCCCCCCCCCCCCCCCCCC"
GROQ_KEY = "gsk_FAKEKEY123456789012345678901234567890"


class RedactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = SecretRegistry([TOKEN, GROQ_KEY])

    def test_exact_secrets_are_redacted(self) -> None:
        text = f"Authorization: Bearer {GROQ_KEY} | discord={TOKEN}"
        result = self.registry.redact(text)
        self.assertEqual(result, f"Authorization: Bearer {REDACTED} | discord={REDACTED}")
        self.assertNotIn(TOKEN, result)
        self.assertNotIn(GROQ_KEY, result)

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

    def test_friendly_error_message_has_no_traceback_or_secrets(self) -> None:
        message = friendly_error_message()
        self.assertNotIn("Traceback", message)
        self.assertNotIn(TOKEN, message)
        self.assertNotIn(GROQ_KEY, message)
        self.assertIn("eroare", message.lower())


if __name__ == "__main__":
    unittest.main()
