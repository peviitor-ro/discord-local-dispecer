"""Teste pentru comenzile agentului (#5): !help, !check, registry. Fără rețea."""

from __future__ import annotations

import io
import logging
import unittest
from unittest.mock import patch

from commands.check import register as register_check
from commands.help import register as register_help
from commands.registry import Command, CommandRegistry
from providers.groq import ProviderResponse


class CommandRegistryTests(unittest.TestCase):
    def test_register_and_get(self) -> None:
        registry = CommandRegistry()

        async def handler(content: str) -> str:
            return "ok"

        registry.register(Command(name="help", handler=handler, description="desc help"))
        self.assertIsNotNone(registry.get("help"))
        self.assertIsNone(registry.get("nonexistent"))

    def test_list_names_and_descriptions(self) -> None:
        registry = CommandRegistry()

        async def h1(content: str) -> str:
            return "a"

        async def h2(content: str) -> str:
            return "b"

        registry.register(Command(name="check", handler=h2, description="health check"))
        registry.register(Command(name="help", handler=h1, description="list commands"))
        self.assertEqual(registry.list_names(), ("check", "help"))
        descs = registry.list_descriptions()
        self.assertIn("!check — health check", descs)
        self.assertIn("!help — list commands", descs)


class HelpCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.role_text = "Ești un asistent tehnic."

    async def test_help_lists_commands_and_role(self) -> None:
        register_help(self.registry, self.role_text)
        cmd = self.registry.get("help")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!help")
        self.assertIn("!help — listează comenzile și rolul agentului", reply)
        self.assertIn(self.role_text, reply)
        self.assertIn("🤖 **Comenzi active:**", reply)
        self.assertIn("📋 **Rol agent:**", reply)


class CheckCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_check_command")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    async def test_check_returns_health_text_on_success(self) -> None:
        fake_response = ProviderResponse(ok=True, text="pong")

        async def fake_generate(
            prompt: str, system_prompt: str | None = None
        ) -> ProviderResponse:
            return fake_response

        with patch("commands.check.groq_generate", fake_generate):
            register_check(
                self.registry,
                cooldown_seconds=2.0,
                max_input_chars=8000,
                timeout_seconds=25.0,
            )
            cmd = self.registry.get("check")
            self.assertIsNotNone(cmd)
            reply = await cmd.handler("!check")
            self.assertIn("✅ Conexiune Groq: OK", reply)
            self.assertIn("⏱️ Latență:", reply)
            self.assertIn("🤖 Model:", reply)
            self.assertIn("🛡️ Securitate:", reply)
            self.assertIn("• Cooldown: 2.0s", reply)
            self.assertIn("• Input max: 8000 caractere", reply)
            self.assertIn("• Timeout: 25.0s", reply)

    async def test_check_returns_error_on_failure(self) -> None:
        fake_response = ProviderResponse(
            ok=False,
            text="",
            error="⚠️ A apărut o eroare temporară. Încearcă din nou mai târziu.",
        )

        async def fake_generate(
            prompt: str, system_prompt: str | None = None
        ) -> ProviderResponse:
            return fake_response

        with patch("commands.check.groq_generate", fake_generate):
            register_check(
                self.registry,
                cooldown_seconds=2.0,
                max_input_chars=8000,
                timeout_seconds=25.0,
            )
            cmd = self.registry.get("check")
            self.assertIsNotNone(cmd)
            reply = await cmd.handler("!check")
            self.assertIn("❌ Conexiune Groq:", reply)


if __name__ == "__main__":
    unittest.main()
