"""Teste pentru comenzile agentului (#5, #37): !help, !check, registry. Fără rețea."""

from __future__ import annotations

import io
import json
import logging
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import commands.check as check_module
from commands.check import register as register_check
from commands.dispatch import DISCORD_MAX_CHARS, split_for_discord
from commands.github import github_chain, register as register_github, run_agy, run_github_chain
from commands.heal import (
    HEAL_CHANNEL,
    build_heal_prompt,
    build_transcript,
    parse_candidates,
    register as register_heal,
)
from commands.help import register as register_help
from commands.registry import Command, CommandRegistry
from commands.task import CliLimitRegistry
from providers.groq import ProviderResponse
from providers.openrouter import DEFAULT_FREE_MODELS
from security.config import DEFAULT_TASK_PROVIDERS
from security.redaction import REDACTED, SecretRegistry
from security.resource_guards import RATE_LIMIT_MESSAGE, Cooldown
from tools.github import ToolResult

FAKE_KEY = "gsk_FAKEKEY123456789012345678901234567890"
FAKE_TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAA.BBBBBB.CCCCCCCCCCCCCCCCCCCCCCCCCCC"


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


class GithubCommandTests(unittest.IsolatedAsyncioTestCase):
    """!github (#111): lanț configurat + agy, gărzi și redacție; fără subprocess/rețea."""

    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.secrets = SecretRegistry([FAKE_KEY, FAKE_TOKEN])
        self.logger = logging.getLogger("test_github_command")
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(io.StringIO()))
        self.logger.propagate = False
        self.cooldown = Cooldown(0)
        self.limits = type("L", (), {"max_input_chars": 8000, "timeout_seconds": 25.0})()

    def _register(self, *, provider_call=None, chain=None):
        register_github(
            self.registry,
            role_text="Ești asistentul proiectului.",
            provider_call=provider_call,
            chain=chain,
            cooldown=self.cooldown,
            limits=self.limits,
            secrets=self.secrets,
            logger=self.logger,
        )
        return self.registry.get("github")

    async def test_github_usage_when_empty(self) -> None:
        cmd = self._register()
        self.assertIn("Folosire", await cmd.handler("!github"))

    async def test_github_no_cli_installed(self) -> None:
        cmd = self._register()
        with patch("commands.github.find_cli", return_value=None):
            reply = await cmd.handler("!github clone repo X")
        self.assertIn("Niciun CLI configurat", reply)

    async def test_github_early_returns_respect_cooldown(self) -> None:
        # #138: folosirea greșită / CLI lipsă nu ocolesc cooldown-ul.
        self.cooldown = Cooldown(2.0)
        cmd = self._register()
        self.assertIn("Folosire", await cmd.handler("!github"))
        self.assertEqual(await cmd.handler("!github"), "")
        with patch("commands.github.find_cli", return_value=None):
            self.assertEqual(await cmd.handler("!github clone repo X"), "")

    async def test_github_builds_prompt_and_redacts_output(self) -> None:
        prompts: list[str] = []

        async def fake_provider(prompt: str) -> ProviderResponse:
            prompts.append(prompt)
            return ProviderResponse(ok=True, text=f"clone ok cu {FAKE_KEY}", provider="agy")

        cmd = self._register(provider_call=fake_provider, chain=("agy",))
        reply = await cmd.handler("!github clone repo X")
        self.assertIn("Ești asistentul proiectului.", prompts[0])
        self.assertIn("tools/github.py", prompts[0])
        self.assertIn("Cerere: clone repo X", prompts[0])
        self.assertNotIn(FAKE_KEY, reply)
        self.assertIn(REDACTED, reply)

    async def test_github_redacts_role_secrets_in_prompt(self) -> None:
        prompts: list[str] = []

        async def fake_provider(prompt: str) -> ProviderResponse:
            prompts.append(prompt)
            return ProviderResponse(ok=True, text="ok", provider="agy")

        register_github(
            self.registry,
            role_text=f"Rol cu {FAKE_KEY} și ghp_0123456789abcdefghijklmnopqrstuvwxyz",
            provider_call=fake_provider,
            chain=("agy",),
            cooldown=self.cooldown,
            limits=self.limits,
            secrets=self.secrets,
            logger=self.logger,
        )
        cmd = self.registry.get("github")
        self.assertIsNotNone(cmd)
        await cmd.handler("!github clone repo X")
        self.assertNotIn(FAKE_KEY, prompts[0])
        self.assertNotIn("ghp_0123456789abcdefghijklmnopqrstuvwxyz", prompts[0])

    async def test_run_github_chain_falls_back_on_rate_limit_and_missing_cli(self) -> None:
        tried: list[str] = []

        async def fake_opencode(prompt: str, **kwargs) -> ProviderResponse:
            tried.append("opencode")
            return ProviderResponse(ok=False, error="rate-limit", status_code=429)

        async def fake_kilo(prompt: str, **kwargs) -> ProviderResponse:
            tried.append("kilo")
            return ProviderResponse(ok=False, error="kilo nu este instalat")

        async def fake_agy(prompt: str, **kwargs) -> ProviderResponse:
            tried.append("agy")
            return ProviderResponse(ok=True, text="PR creat", provider="agy")

        with patch.dict(
            "commands.github.GITHUB_RUNNERS",
            {"opencode": fake_opencode, "kilo": fake_kilo, "agy": fake_agy},
        ):
            result = await run_github_chain("clone repo X", chain=("opencode", "kilo", "agy"))
        self.assertEqual(tried, ["opencode", "kilo", "agy"])
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "agy")

    async def test_run_github_chain_all_rate_limited_returns_429(self) -> None:
        async def limited(prompt: str, **kwargs) -> ProviderResponse:
            return ProviderResponse(ok=False, error="rate-limit", status_code=429)

        with patch.dict("commands.github.GITHUB_RUNNERS", {"opencode": limited, "agy": limited}):
            result = await run_github_chain("clone repo X", chain=("opencode", "agy"))
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 429)

    async def test_run_agy_redacts_output(self) -> None:
        class FakeProc:
            returncode = 0

            async def communicate(self):
                return (f"gata {FAKE_KEY}".encode(), b"")

        async def fake_create_subprocess_exec(*args, **kwargs):
            self.assertEqual(args[1:3], ("-p", "clone repo X" + " Execute directly without asking for confirmation."))
            self.assertIn("--mode", args)
            self.assertIn("auto", args)
            return FakeProc()

        with patch("commands.github.find_cli", return_value="/usr/local/bin/agy"), patch(
            "commands.github.asyncio.create_subprocess_exec", side_effect=fake_create_subprocess_exec
        ):
            result = await run_agy("clone repo X", secrets=self.secrets)
        self.assertTrue(result.ok)
        self.assertNotIn(FAKE_KEY, result.text)
        self.assertIn(REDACTED, result.text)

    async def test_run_github_chain_respects_limit_registry_and_shared_skip(self) -> None:
        # #214: același registru partajat cu !task sare peste CLI-urile deja limitate (ex. opencode).
        reg = CliLimitRegistry(None, secrets=self.secrets)
        reg.record_limit("opencode", reason="limită din !task", retry_after=300.0)
        calls: list[str] = []

        async def fake_opencode(prompt: str, **kwargs) -> ProviderResponse:
            calls.append("opencode")
            return ProviderResponse(ok=True, text="oc", provider="opencode")

        async def fake_kilo(prompt: str, **kwargs) -> ProviderResponse:
            calls.append("kilo")
            return ProviderResponse(ok=False, error="kilo nu este instalat")

        async def fake_agy(prompt: str, **kwargs) -> ProviderResponse:
            calls.append("agy")
            return ProviderResponse(ok=True, text="agy ok", provider="agy")

        with patch.dict(
            "commands.github.GITHUB_RUNNERS",
            {"opencode": fake_opencode, "kilo": fake_kilo, "agy": fake_agy},
        ):
            result = await run_github_chain(
                "list repo", chain=("opencode", "kilo", "agy"), limit_registry=reg
            )
            self.assertTrue(result.ok)
            self.assertEqual(calls, ["kilo", "agy"])  # opencode a fost sărit complet
            self.assertTrue(reg.is_limited("opencode"))

            # Și agy lovește limita → îl reținem și nu îl mai reîncercăm la următoarea comandă.
        async def limited_agy(prompt: str, **kwargs) -> ProviderResponse:
            calls.append("agy-429")
            return ProviderResponse(
                ok=False, error="rate-limit: quota exceeded", status_code=429, retry_after=600.0
            )

        with patch.dict(
            "commands.github.GITHUB_RUNNERS",
            {"kilo": fake_kilo, "agy": limited_agy},
        ):
            await run_github_chain("list repo", chain=("kilo", "agy"), limit_registry=reg)
            self.assertTrue(reg.is_limited("agy"))
            self.assertEqual(reg.get("agy")["retry_after"], 600.0)  # type: ignore[index]

            calls.clear()
            r_blocked = await run_github_chain(
                "list repo", chain=("kilo", "agy"), limit_registry=reg
            )
            # kilo lipsește (nu e limită), agy e sărit din registru → kilo e singurul apelat, iar rezultatul e 429.
            self.assertFalse(r_blocked.ok)
            self.assertEqual(r_blocked.status_code, 429)
            self.assertIsNone(r_blocked.retry_after)
            self.assertEqual(calls, ["kilo"])

        # Verificare separată curată: toți providerii din chain sunt săriți → niciun runner apelat.
        reg2 = CliLimitRegistry(None)
        reg2.record_limit("opencode")
        reg2.record_limit("agy")

        async def should_not_run(prompt: str, **kwargs) -> ProviderResponse:
            raise AssertionError("runner nu trebuia apelat pentru CLI limitat")

        with patch.dict(
            "commands.github.GITHUB_RUNNERS",
            {"opencode": should_not_run, "agy": should_not_run},
        ):
            blocked = await run_github_chain(
                "x", chain=("opencode", "agy"), limit_registry=reg2
            )
        self.assertFalse(blocked.ok)
        self.assertEqual(blocked.status_code, 429)
        self.assertIsNone(blocked.retry_after)

    async def test_run_agy_rate_limit_preserves_reason_and_retry_after(self) -> None:
        # #214: motivul și retry-after de la agy nu se mai pierd în șirul generic "rate-limit".
        class FakeProc:
            returncode = 1

            async def communicate(self):
                return (b"Error: quota exceeded for model; retry-after: 60", b"")

        with patch("commands.github.find_cli", return_value="/usr/local/bin/agy"), patch(
            "commands.github.asyncio.create_subprocess_exec",
            side_effect=lambda *a, **kw: FakeProc(),
        ):
            result = await run_agy("clone repo X", secrets=self.secrets)
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, 429)
        self.assertIn("quota exceeded", result.error or "")
        self.assertEqual(result.retry_after, 60.0)

    def test_github_chain_respects_configured_providers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("TASK_PROVIDERS=kilo,agy\n", encoding="utf-8")
            self.assertEqual(github_chain(env), ("kilo", "agy"))
            # #224: defaultul include deja agy, fără duplicare în lanțul !github.
            self.assertEqual(github_chain(Path(tmp) / "missing.env"), DEFAULT_TASK_PROVIDERS)


class HelpCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.role_text = "Ești un asistent tehnic."
        self.secrets = SecretRegistry([FAKE_KEY, FAKE_TOKEN])

    async def test_help_lists_commands_and_role(self) -> None:
        register_help(self.registry, self.role_text, secrets=self.secrets)
        cmd = self.registry.get("help")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!help")
        self.assertIn("!help — listează comenzile și rolul agentului", reply)
        self.assertIn(self.role_text, reply)
        self.assertIn("🤖 **Comenzi active:**", reply)
        self.assertIn("📋 **Rol agent:**", reply)

    async def test_help_redacts_secret_in_role_text(self) -> None:
        role_with_secret = f"Asistent cu cheie {FAKE_KEY}"
        register_help(self.registry, role_with_secret, secrets=self.secrets)
        cmd = self.registry.get("help")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!help")
        self.assertNotIn(FAKE_KEY, reply)
        self.assertIn(REDACTED, reply)

    async def test_help_respects_cooldown(self) -> None:
        # #138: !help nu trece prin dispatch_message, dar aplică aceeași gardă.
        cooldown = Cooldown(2.0)
        register_help(self.registry, self.role_text, secrets=self.secrets, cooldown=cooldown)
        cmd = self.registry.get("help")
        assert cmd is not None
        self.assertIn("🤖 **Comenzi active:**", await cmd.handler("!help"))
        self.assertEqual(await cmd.handler("!help"), "")


class CheckCommandTests(unittest.IsolatedAsyncioTestCase):
    """!check e testat cu provideri înjetați, fără patch pe modul (#37, #97)."""

    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_check_command")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))
        self.cooldown = Cooldown(2.0)
        self.secrets = SecretRegistry([FAKE_KEY, FAKE_TOKEN])

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    def _register(self, provider_calls) -> None:
        register_check(
            self.registry,
            provider_calls=provider_calls,
            cooldown=self.cooldown,
            cooldown_seconds=2.0,
            max_input_chars=8000,
            timeout_seconds=25.0,
            secrets=self.secrets,
            logger=self.logger,
        )

    async def test_check_enforces_timeout_per_probe(self) -> None:
        import asyncio

        async def slow_openrouter(prompt: str) -> ProviderResponse:
            await asyncio.sleep(0.3)
            return ProviderResponse(ok=True, text="pong", provider="openrouter")

        async def fast_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="groq")

        self.cooldown = Cooldown(0)
        register_check(
            self.registry,
            provider_calls={"openrouter": slow_openrouter, "groq": fast_groq},
            cooldown=self.cooldown,
            cooldown_seconds=2.0,
            max_input_chars=8000,
            timeout_seconds=0.05,
            secrets=self.secrets,
            logger=self.logger,
        )
        cmd = self.registry.get("check")
        assert cmd is not None
        reply = await cmd.handler("!check")
        self.assertIn("❌ OpenRouter: eșec", reply)
        self.assertIn("✅ Groq: OK", reply)
        self.assertIn("⏱️ Timeout: 0.05s", reply)

    async def test_check_returns_health_text_on_success(self) -> None:
        openrouter_response = ProviderResponse(
            ok=True, text="pong", provider="openrouter", model="openrouter/free"
        )
        groq_response = ProviderResponse(
            ok=True, text="pong", provider="groq", model="openai/gpt-oss-120b"
        )
        prompts: list[str] = []

        async def fake_openrouter(prompt: str) -> ProviderResponse:
            prompts.append(prompt)
            return openrouter_response

        async def fake_groq(prompt: str) -> ProviderResponse:
            prompts.append(prompt)
            return groq_response

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!check")
        self.assertEqual(prompts, ["ping", "ping"])
        self.assertIn("🔁 Ordine fallback: OpenRouter → Groq", reply)
        self.assertIn("✅ OpenRouter: OK (", reply)
        self.assertIn("✅ Groq: OK (", reply)
        self.assertIn("openrouter/free", reply)
        self.assertIn("🛡️ Securitate:", reply)
        self.assertIn("• Cooldown: 2.0s", reply)
        self.assertIn("• Input max: 8000 caractere", reply)
        self.assertIn("⏱️ Timeout: 25.0s", reply)
        self.assertIn("💬 Răspuns de test:", reply)
        self.assertIn("pong", reply)
        self.assertIn("📋 Modele configurate:", reply)
        self.assertIn("OpenRouter:", reply)
        self.assertIn("Groq:", reply)

    async def test_check_afiseaza_modele_configurate(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="openrouter")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="groq")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        with tempfile.TemporaryDirectory() as tmp:
            openrouter_env = Path(tmp) / "openrouter.env"
            openrouter_env.write_text("OPENROUTER_API_KEY=sk-or-fake\n", encoding="utf-8")
            groq_env = Path(tmp) / "groq.env"
            groq_env.write_text("GROQ_API_KEY=gsk_fake\n", encoding="utf-8")
            with (
                patch.object(check_module, "OPENROUTER_ENV", openrouter_env),
                patch.object(check_module, "GROQ_ENV", groq_env),
            ):
                reply = await cmd.handler("!check")
        self.assertIn("📋 Modele configurate:", reply)
        self.assertIn("OpenRouter: openrouter/free — configurat", reply)
        self.assertIn("fallback: " + ", ".join(DEFAULT_FREE_MODELS), reply)
        self.assertIn("Groq: openai/gpt-oss-120b — configurat", reply)
        self.assertIn("fallback: openai/gpt-oss-120b, openai/gpt-oss-20b, qwen/qwen3.8-27b", reply)

    async def test_check_afiseaza_modele_neconfigurate(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="openrouter")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong", provider="groq")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        with tempfile.TemporaryDirectory() as tmp:
            openrouter_env = Path(tmp) / "openrouter.env"
            openrouter_env.write_text("OPENROUTER_API_KEY=\n", encoding="utf-8")
            groq_env = Path(tmp) / "groq.env"
            groq_env.write_text("GROQ_API_KEY=\n", encoding="utf-8")
            with (
                patch.object(check_module, "OPENROUTER_ENV", openrouter_env),
                patch.object(check_module, "GROQ_ENV", groq_env),
            ):
                reply = await cmd.handler("!check")
        self.assertIn("OpenRouter: openrouter/free — neconfigurat", reply)
        self.assertIn("Groq: openai/gpt-oss-120b — neconfigurat", reply)

    async def test_check_reports_one_provider_failed(self) -> None:
        openrouter_response = ProviderResponse(
            ok=True, text="pong", provider="openrouter", model="openrouter/free"
        )

        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return openrouter_response

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(
                ok=False, error="timeout", provider="groq", model="openai/gpt-oss-120b"
            )

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!check")
        self.assertIn("🔁 Ordine fallback: OpenRouter → Groq", reply)
        self.assertIn("✅ OpenRouter: OK (", reply)
        self.assertIn("❌ Groq: eșec (", reply)

    async def test_check_reports_all_providers_failed(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=False, error="down", provider="openrouter")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=False, error="down", provider="groq")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!check")
        self.assertIn("❌ OpenRouter: eșec (", reply)
        self.assertIn("❌ Groq: eșec (", reply)
        self.assertIn("💬 Răspuns de test:", reply)

    async def test_check_all_providers_429_extends_cooldown(self) -> None:
        def rate_limited(prompt: str) -> ProviderResponse:
            return ProviderResponse(
                ok=False,
                error=RATE_LIMIT_MESSAGE,
                status_code=429,
                retry_after=30.0,
                provider="openrouter",
            )

        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return rate_limited(prompt)

        async def fake_groq(prompt: str) -> ProviderResponse:
            return rate_limited(prompt)

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        first = await cmd.handler("!check")
        self.assertIn("❌ OpenRouter: eșec (", first)
        self.assertIn("❌ Groq: eșec (", first)
        self.assertIn("💬 Răspuns de test:", first)
        second = await cmd.handler("!check")
        self.assertEqual(second, "")

    async def test_check_cooldown_blocks_second_call(self) -> None:
        calls = 0

        async def fake_openrouter(prompt: str) -> ProviderResponse:
            nonlocal calls
            calls += 1
            return ProviderResponse(ok=True, text="pong")

        async def fake_groq(prompt: str) -> ProviderResponse:
            nonlocal calls
            calls += 1
            return ProviderResponse(ok=True, text="pong")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        first = await cmd.handler("!check")
        second = await cmd.handler("!check")
        self.assertNotEqual(first, "")
        self.assertEqual(second, "")
        self.assertEqual(calls, 2)

    async def test_check_redacts_secret_in_response(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text=f"pong cu cheie {FAKE_KEY}")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        reply = await cmd.handler("!check")
        self.assertNotIn(FAKE_KEY, reply)
        self.assertIn(REDACTED, reply)

    async def test_check_provider_exception_returns_report(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            raise RuntimeError(f"eroare cu cheie {FAKE_KEY}")

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="pong")

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        reply = await cmd.handler("!check")
        self.assertIn("❌ OpenRouter: eșec (", reply)
        self.assertIn("✅ Groq: OK (", reply)
        self.assertNotIn(FAKE_KEY, self.stream.getvalue())

    async def test_check_long_reply_is_paginated_as_whole(self) -> None:
        async def fake_openrouter(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="x" * 5000)

        async def fake_groq(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="y" * 5000)

        self._register({"openrouter": fake_openrouter, "groq": fake_groq})
        cmd = self.registry.get("check")
        reply = await cmd.handler("!check")
        self.assertEqual(len(split_for_discord(reply)), 3)
        for chunk in split_for_discord(reply):
            self.assertLessEqual(len(chunk), DISCORD_MAX_CHARS)
        self.assertIn("🔁 Ordine fallback: OpenRouter → Groq", reply)


class VersionCommandTests(unittest.IsolatedAsyncioTestCase):
    """!version (#202): fără LLM, fără rețea, sursă unică pyproject.toml, cooldown și fallbackuri."""

    def setUp(self) -> None:
        self.registry = CommandRegistry()

    def _register(self, *, cooldown=None, root_dir=None):
        from commands.version import ROOT_DIR, register as register_version

        kwargs = {}
        if root_dir is not None:
            kwargs["root_dir"] = root_dir
        register_version(self.registry, cooldown=cooldown, **kwargs)
        return self.registry.get("version"), ROOT_DIR

    async def test_version_matches_pyproject_and_instance_identity(self) -> None:
        import platform
        import socket
        import tomllib

        from providers.fallback import PROVIDER_ORDER

        cmd, root_dir = self._register()
        reply = await cmd.handler("!version")
        with (root_dir / "pyproject.toml").open("rb") as fh:
            expected_version = tomllib.load(fh)["project"]["version"]
        self.assertIn(f"🏷️ Bridge: v{expected_version}", reply)
        self.assertIn(f"Folder: {root_dir.name} · Serviciu: {root_dir.name}.service", reply)
        self.assertNotIn(str(root_dir), reply)
        self.assertIn(socket.gethostname(), reply)
        self.assertIn(platform.python_version(), reply)
        labels = {"openrouter": "OpenRouter", "groq": "Groq"}
        expected_fallback = " → ".join(labels.get(name, name) for name in PROVIDER_ORDER)
        self.assertIn(f"🔁 Fallback LLM: {expected_fallback}", reply)

    async def test_version_respects_cooldown(self) -> None:
        cmd, _ = self._register(cooldown=Cooldown(60.0))
        self.assertIn("🏷️ Bridge:", await cmd.handler("!version"))
        self.assertEqual(await cmd.handler("!version"), "")

    async def test_version_reports_boot_commit_and_warns_when_disk_differs(self) -> None:
        # #256: git pull pe disc fără restart — !version trebuie să arate buildul procesului și să avertizeze.
        with patch("commands.version._git_describe", side_effect=["v0.1-4-old1234", "v0.1-6-e6e953c"]):
            cmd, _ = self._register()
            reply = await cmd.handler("!version")
        lines = reply.splitlines()
        self.assertIn("Commit: v0.1-4-old1234", lines[0])
        self.assertNotIn("v0.1-6-e6e953c", lines[0])
        self.assertTrue(any("v0.1-6-e6e953c" in line and "restart" in line for line in lines[1:]), reply)
        self.assertIn("systemctl restart", reply)

    async def test_version_no_drift_warning_when_disk_matches_boot(self) -> None:
        with patch("commands.version._git_describe", return_value="v0.1-6-e6e953c"):
            cmd, _ = self._register()
            reply = await cmd.handler("!version")
        self.assertIn("Commit: v0.1-6-e6e953c", reply)
        self.assertEqual(reply.count("v0.1-6-e6e953c"), 1)
        self.assertNotIn("⚠️", reply)

    async def test_version_missing_or_corrupt_pyproject_does_not_crash(self) -> None:
        for content in (None, "[project\nversion=", "project = 5", '[project]\nversion = ""'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "bridge-test"
                root.mkdir()
                if content is not None:
                    (root / "pyproject.toml").write_text(content, encoding="utf-8")
                cmd, _ = self._register(root_dir=root)
                reply = await cmd.handler("!version")
                self.assertIn("🏷️ Bridge: necunoscută", reply)
                self.assertIn("Folder: bridge-test · Serviciu: bridge-test.service", reply)
                self.assertNotIn(str(root), reply)
                self.assertIn("Commit: indisponibil", reply)

    async def test_git_errors_timeout_and_stderr_never_leak(self) -> None:
        import subprocess

        for is_error, outcome in (
            (True, subprocess.TimeoutExpired(cmd="git", timeout=2)),
            (True, OSError("git missing")),
            (False, subprocess.CompletedProcess(["git"], returncode=128, stdout="", stderr="fatal secret")),
        ):
            with self.subTest(outcome=type(outcome).__name__):
                mock_kwargs = {"side_effect" if is_error else "return_value": outcome}
                with patch("commands.version.subprocess.run", **mock_kwargs):
                    from commands.version import build_version_text

                    reply = build_version_text(root_dir=Path("/tmp"))
                self.assertIn("Commit: indisponibil", reply)
                self.assertNotIn("fatal secret", reply)
                self.assertNotIn("git missing", reply)

    async def test_git_describe_output_is_sanitized(self) -> None:
        import subprocess

        long_tag = "v" + ("x" * 120) + "\nlinie injectată\n"
        fake = subprocess.CompletedProcess(["git"], returncode=0, stdout=long_tag, stderr="")
        with patch("commands.version.subprocess.run", return_value=fake) as run_mock:
            from commands.version import build_version_text

            reply = build_version_text(root_dir=Path("/tmp"))
        self.assertNotIn("linie injectată", reply)
        self.assertNotIn(("x" * 81), reply)
        kwargs = run_mock.call_args.kwargs
        self.assertEqual(kwargs.get("timeout"), 2)
        self.assertNotIn("shell", kwargs)

    async def test_registered_in_build_command_registry_and_listed_in_help(self) -> None:
        import importlib.util

        from pathlib import Path as P

        spec = importlib.util.spec_from_file_location(
            "discord_agent_for_version_test", P(__file__).resolve().parents[1] / "discord-agent.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from security.resource_guards import ResourceLimits

        registry = module.build_command_registry("", ResourceLimits(), Cooldown(0))
        self.assertIn("version", registry.list_names())
        help_cmd = registry.get("help")
        help_text = await help_cmd.handler("!help")
        self.assertIn("!version — arată versiunea", help_text)


class _FailingChannelState:
    class _User:
        id = 1

    user = _User()


class _FailingChannel:
    """A channel whose history cannot be read, with secrets in the error."""

    _state = _FailingChannelState()

    async def history(self, limit=50):
        raise RuntimeError(
            f"discord HTTPException: token {FAKE_KEY} at /home/secret/.config"
        )
        yield  # pragma: no cover - makes this an async generator


class _HealAuthor:
    def __init__(self, user_id: int, name: str = "user", bot: bool = False) -> None:
        self.id = user_id
        self.bot = bot
        self._name = name

    def __str__(self) -> str:
        return self._name


def _heal_message(mid: int, content: str, *, user_id: int = 42, bot: bool = False, reply_to: int | None = None):
    return SimpleNamespace(
        id=mid,
        content=content,
        author=_HealAuthor(user_id, "bridge" if user_id == 1 else "user", bot),
        created_at=datetime(2026, 12, 31, 10, 25, 34, tzinfo=timezone.utc),
        reference=SimpleNamespace(message_id=reply_to) if reply_to else None,
    )


class _FakeHistoryChannel:
    _state = _FailingChannelState()

    def __init__(self, newest_first):
        self._messages = list(newest_first)

    async def history(self, limit=50):
        for m in self._messages[:limit]:
            yield m


class HealParsingTests(unittest.TestCase):
    def test_transcript_has_ids_local_datetime_labels_and_redacts(self) -> None:
        secrets = SecretRegistry([FAKE_KEY])
        oldest = _heal_message(100, f"eroare cu {FAKE_KEY}", reply_to=99)
        newest = _heal_message(200, "răspuns bot", user_id=1)
        # channel.history întoarce cronologic descrescător (newest first).
        text = build_transcript([newest, oldest], client_user_id=1, secrets=secrets)

        expected_ts = datetime(2026, 12, 31, 10, 25, 34, tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        self.assertIn(f"[id=100] {expected_ts}", text)
        self.assertIn("user [USER] (reply-to 99):", text)
        self.assertIn(f"[id=200] {expected_ts} bridge [BRIDGE]: răspuns bot", text)
        self.assertLess(text.index("[id=100]"), text.index("[id=200]"))
        self.assertNotIn(FAKE_KEY, text)
        self.assertIn(REDACTED, text)

    def test_prompt_states_schema_message_ids_and_readonly(self) -> None:
        prompt = build_heal_prompt("linie transcript [id=123]")
        for key in ('"title"', '"symptom"', '"root_cause"', '"root_cause_confirmed"', '"code_refs"', '"message_ids"'):
            self.assertIn(key, prompt)
        self.assertIn("[id=...]", prompt)
        self.assertIn("read-only", prompt)
        self.assertIn("[]", prompt)
        self.assertIn("<<<\nlinie transcript [id=123]\n>>>", prompt)

    def test_parse_candidates_strict_filters(self) -> None:
        payload = [
            {"title": "A", "root_cause_confirmed": True, "code_refs": ["commands/heal.py:33"], "message_ids": ["100", "100"]},
            # Timestamp-uri în loc de ID-uri Discord (exact ce s-a întâmplat live la #256/#257/#258).
            {"title": "B timestamps", "root_cause_confirmed": True, "code_refs": ["commands/heal.py:33"], "message_ids": ["10:25:34"]},
            # ID numeric, dar care nu există în transcript.
            {"title": "C unknown", "root_cause_confirmed": True, "code_refs": ["commands/heal.py:33"], "message_ids": ["999999"]},
            # Stringul "false" este truthy în Python, dar nu trebuie acceptat ca boolean true.
            {"title": "D string false", "root_cause_confirmed": "false", "code_refs": ["commands/heal.py:33"], "message_ids": ["100"]},
            # Doar referințe inexistente / în afara repo-ului.
            {"title": "E bad refs", "root_cause_confirmed": True, "code_refs": ["../outside.py:1", "nu_exista.py:1"], "message_ids": ["100"]},
            # Titlu gol → respins (altfel gh issue create ar eșua).
            {"title": "  ", "root_cause_confirmed": True, "code_refs": ["commands/heal.py:33"], "message_ids": ["100"]},
            # Scalar pentru message_ids și string pentru code_refs → acceptate, normalizate.
            {"title": "F", "root_cause_confirmed": True, "code_refs": "commands/heal.py:10", "message_ids": 200},
        ]
        out = parse_candidates("Iată rezultatul:\n```json\n" + json.dumps(payload) + "\n```", {"100", "200"})
        self.assertEqual([c["title"] for c in out], ["A", "F"])
        self.assertEqual(out[0]["message_ids"], ["100"])
        self.assertEqual(out[1]["message_ids"], ["200"])
        self.assertEqual(out[1]["code_refs"], ["commands/heal.py:10"])


class HealCommandTests(unittest.IsolatedAsyncioTestCase):
    """!heal: erori sigure (#231), creare/deduplicare issue-uri și limită (#257)."""

    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.secrets = SecretRegistry([FAKE_KEY, FAKE_TOKEN])
        self.logger = logging.getLogger("test_heal_command")
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(io.StringIO()))
        self.logger.propagate = False
        register_heal(
            self.registry,
            cooldown=Cooldown(0),
            limits=type("L", (), {"max_input_chars": 8000, "timeout_seconds": 25.0})(),
            secrets=self.secrets,
            logger=self.logger,
        )
        self.command = self.registry.get("heal")

    async def _run_with_llm(self, messages, candidates):
        channel = _FakeHistoryChannel(messages)
        llm_response = ProviderResponse(ok=True, text=json.dumps(candidates), provider="opencode")
        list_result = ToolResult(True, json.dumps([{"body": "test\n<!-- bridge-heal: 101,102 -->\n"}]))
        create_calls = []
        create_counter = {"n": 900}

        async def fake_run_argv(argv, **kwargs):
            if list(argv[:2]) == ["gh", "issue"] and list(argv[2:3]) == ["list"]:
                return list_result
            create_calls.append(tuple(argv))
            create_counter["n"] += 1
            return ToolResult(True, f"https://github.com/peviitor-ro/discord-local-dispecer/issues/{create_counter['n']}")

        token = HEAL_CHANNEL.set(channel)
        try:
            with patch("commands.task.run_task_chain", new=AsyncMock(return_value=llm_response)) as chain_mock, patch(
                "commands.heal.run_argv", new=AsyncMock(side_effect=fake_run_argv)
            ):
                reply = await self.command.handler("!heal")
                self.last_prompt = chain_mock.await_args.args[0]
        finally:
            HEAL_CHANNEL.reset(token)
        return reply, create_calls

    async def test_history_exception_is_not_returned_and_is_redacted(self) -> None:
        token = HEAL_CHANNEL.set(_FailingChannel())
        try:
            with self.assertLogs(self.logger, level="WARNING") as logs:
                reply = await self.command.handler("!heal")
        finally:
            HEAL_CHANNEL.reset(token)

        self.assertEqual(reply, "⚠️ Nu pot citi istoricul canalului.")
        self.assertNotIn(FAKE_KEY, reply)
        self.assertNotIn("/home/secret", reply)
        logged = "\n".join(logs.output)
        self.assertIn(REDACTED, logged)
        self.assertNotIn(FAKE_KEY, logged)

    async def test_dedup_existing_and_intra_run_and_limit_on_created(self) -> None:
        # history returnează newest first; transcriptul trebuie să conțină ID-urile 101..106.
        messages = [_heal_message(100 + i, f"mesaj {100 + i}") for i in range(6, 0, -1)]

        def cand(title, ids):
            return {
                "title": title,
                "symptom": f"simptom {title}",
                "root_cause": f"cauză {title}",
                "root_cause_confirmed": True,
                "code_refs": ["commands/heal.py:33"],
                "message_ids": ids,
            }

        candidates = [
            cand("duplicat existent", ["101"]),          # deja în markerul bridge-heal: 101,102
            cand("nou 1", ["103"]),                      # creat
            cand("duplicat în aceeași rulare", ["103"]), # împarte mesajul cu „nou 1” → sărit
            cand("nou 2", ["104"]),                      # creat
            cand("nou 3", ["105"]),                      # creat → atinge MAX_ISSUES=3
            cand("peste limită", ["106"]),               # al 4-lea nou → nu se mai creează
            cand("timestamps inventate", ["10:25:34"]),  # filtrat de parse_candidates → nu e nici candidat
        ]
        reply, create_calls = await self._run_with_llm(messages, candidates)

        self.assertIn("[id=101]", self.last_prompt)
        self.assertIn('"message_ids"', self.last_prompt)
        self.assertIn("Analizate 6 mesaje. Candidați confirmați: 6. Issue-uri create: 3.", reply)
        self.assertEqual(len(create_calls), 3)
        joined = "\n".join(" ".join(c) for c in create_calls)
        self.assertIn("bridge-heal: 103", joined)
        self.assertIn("bridge-heal: 104", joined)
        self.assertIn("bridge-heal: 105", joined)
        self.assertNotIn("10:25:34", joined)
        self.assertIn("Candidate necreate: 3 (duplicate/deja raportate: 2", reply)

    async def test_no_valid_message_ids_creates_nothing(self) -> None:
        messages = [_heal_message(101, "eroare")]
        candidates = [{
            "title": "doar timestamp",
            "symptom": "x",
            "root_cause": "y",
            "root_cause_confirmed": True,
            "code_refs": ["commands/heal.py:33"],
            "message_ids": ["10:25:34"],
        }]
        reply, create_calls = await self._run_with_llm(messages, candidates)
        self.assertIn("Candidați confirmați: 0. Issue-uri create: 0.", reply)
        self.assertEqual(create_calls, [])


if __name__ == "__main__":
    unittest.main()
