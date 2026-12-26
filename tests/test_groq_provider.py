"""Teste unitare pentru provider-ul Groq async (#4). Fără rețea sau secrete reale."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx

from providers.groq import (
    API_URL,
    DEFAULT_MODEL,
    DEFAULT_SYSTEM_PROMPT,
    GroqConfig,
    GroqProvider,
    load_system_prompt,
)
from security.resource_guards import RATE_LIMIT_MESSAGE, TIMEOUT_MESSAGE

FAKE_KEY = "gsk_FAKEKEY123456789012345678901234567890"
FAKE_TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAA.BBBBBB.CCCCCCCCCCCCCCCCCCCCCCCCCCC"
MISSING_ROLE = Path(__file__).resolve().parent / "missing_rol_agent.info"


class GroqProviderTests(unittest.IsolatedAsyncioTestCase):
    def _provider(self, handler, *, config: GroqConfig | None = None, role_path: Path | None = None):
        cfg = config or GroqConfig(api_key=FAKE_KEY, max_input_chars=50, max_output_tokens=128)
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        system_prompt = load_system_prompt(role_path or MISSING_ROLE)
        return GroqProvider(cfg, client=client, system_prompt=system_prompt)

    async def test_successful_response_uses_model_role_and_token_limit(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content)
            captured["auth"] = request.headers.get("authorization")
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Salut, sunt dispecerul."}}]},
            )

        with tempfile.TemporaryDirectory() as tmp:
            role = Path(tmp) / "rol_agent.info"
            role.write_text("Ești dispecer tehnic în limba română.\n", encoding="utf-8")
            provider = self._provider(handler, role_path=role)
            result = await provider.generate("Ce faci?")
            await provider.aclose()

        self.assertTrue(result.ok)
        self.assertEqual(result.text, "Salut, sunt dispecerul.")
        self.assertIsNone(result.error)
        self.assertEqual(captured["url"], API_URL)
        self.assertEqual(captured["auth"], f"Bearer {FAKE_KEY}")
        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(body["model"], DEFAULT_MODEL)
        self.assertEqual(body["max_tokens"], 128)
        self.assertEqual(body["messages"][0]["content"], "Ești dispecer tehnic în limba română.")
        self.assertEqual(body["messages"][1]["content"], "Ce faci?")

    async def test_max_input_chars_truncates_prompt(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.content)
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        provider = self._provider(handler)
        result = await provider.generate("x" * 200)
        await provider.aclose()

        self.assertTrue(result.ok)
        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(len(body["messages"][1]["content"]), 50)

    async def test_rate_limit_429_returns_friendly_message_and_retry_after(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                429,
                headers={"retry-after": "5"},
                text=f"Rate limit exceeded for {FAKE_KEY} and {FAKE_TOKEN}",
            )

        provider = self._provider(handler)
        result = await provider.generate("test")
        await provider.aclose()

        self.assertFalse(result.ok)
        self.assertEqual(result.error, RATE_LIMIT_MESSAGE)
        self.assertEqual(result.status_code, 429)
        self.assertEqual(result.retry_after, 5.0)
        for secret in (FAKE_KEY, FAKE_TOKEN, "Rate limit exceeded"):
            self.assertNotIn(secret, result.error or "")
            self.assertNotIn(secret, result.text)

    async def test_timeout_returns_friendly_message(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout(f"timeout while using {FAKE_KEY}", request=request)

        provider = self._provider(handler)
        result = await provider.generate("test")
        await provider.aclose()

        self.assertFalse(result.ok)
        self.assertEqual(result.error, TIMEOUT_MESSAGE)
        self.assertNotIn(FAKE_KEY, result.error or "")

    async def test_server_error_body_with_secret_never_leaks(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text=f"internal error with key {FAKE_KEY} / {FAKE_TOKEN}")

        provider = self._provider(handler)
        result = await provider.generate("test")
        await provider.aclose()

        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 500)
        for secret in (FAKE_KEY, FAKE_TOKEN, "internal error"):
            self.assertNotIn(secret, result.error or "")
            self.assertNotIn(secret, result.text)

    async def test_missing_api_key_returns_controlled_error_without_call(self) -> None:
        called = False

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, json={})

        provider = self._provider(handler, config=GroqConfig(api_key=""))
        result = await provider.generate("test")
        await provider.aclose()

        self.assertFalse(called)
        self.assertFalse(result.ok)
        self.assertIn("configurat", (result.error or "").lower())
        self.assertNotIn("Traceback", result.error or "")

    async def test_malformed_success_payload_is_normalized(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"unexpected": "shape"})

        provider = self._provider(handler)
        result = await provider.generate("test")
        await provider.aclose()

        self.assertFalse(result.ok)
        self.assertNotIn("Traceback", result.error or "")
        self.assertNotIn("unexpected", result.error or "")

    def test_config_from_env_uses_defaults_and_custom_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "groq.env"
            cfg = GroqConfig.from_env(env_file)
            self.assertEqual(cfg.model, DEFAULT_MODEL)
            self.assertEqual(cfg.max_input_chars, 8000)
            self.assertEqual(cfg.max_output_tokens, 4096)
            self.assertEqual(cfg.timeout_seconds, 25.0)

            env_file.write_text(
                f"GROQ_API_KEY={FAKE_KEY}\nGROQ_MODEL=llama-3.1-8b-instant\n"
                "MAX_INPUT_CHARS=4000\nMAX_OUTPUT_TOKENS=1024\nTIMEOUT_SECONDS=10\n",
                encoding="utf-8",
            )
            custom = GroqConfig.from_env(env_file)
            self.assertEqual(custom.api_key, FAKE_KEY)
            self.assertEqual(custom.model, "llama-3.1-8b-instant")
            self.assertEqual(custom.max_input_chars, 4000)
            self.assertEqual(custom.max_output_tokens, 1024)
            self.assertEqual(custom.timeout_seconds, 10.0)

    def test_role_prompt_fallback_when_missing_or_empty(self) -> None:
        self.assertEqual(load_system_prompt(MISSING_ROLE), DEFAULT_SYSTEM_PROMPT)
        with tempfile.TemporaryDirectory() as tmp:
            role = Path(tmp) / "rol_agent.info"
            role.write_text("   \n", encoding="utf-8")
            self.assertEqual(load_system_prompt(role), DEFAULT_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
