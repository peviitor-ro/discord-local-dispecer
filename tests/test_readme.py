"""Test anti-drift: README.md trebuie să corespundă codului real (#39). Fără rețea/secrete."""

from __future__ import annotations

import importlib
import importlib.util
import unittest
from pathlib import Path

from commands import help as help_cmd
from commands import dispatch
from providers import fallback
from providers.groq import DEFAULT_FALLBACK_MODELS, DEFAULT_MODEL as GROQ_MODEL
from providers.openrouter import DEFAULT_FREE_MODELS, DEFAULT_MODEL as OPENROUTER_MODEL
from security.config import WARN_MAX_OUTPUT_TOKENS
from security.resource_guards import Cooldown, RATE_LIMIT_MESSAGE, ResourceLimits, TIMEOUT_MESSAGE

ROOT_DIR = Path(__file__).resolve().parent.parent
README = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
COMMANDS_README = (ROOT_DIR / "commands" / "README.md").read_text(encoding="utf-8")


class ReadmeDriftTests(unittest.TestCase):
    def test_no_stale_bootstrap_or_stub_claims(self) -> None:
        self.assertNotIn("În v0.0.1", README)
        self.assertNotIn("schelet în", README)
        self.assertNotIn("discord-agent.py stub", README)
        self.assertIn("`discord-agent.py`", README)

    def test_commands_match_registered_metadata(self) -> None:
        self.assertIn("| `!help` |", README)
        self.assertIn("| `!check` |", README)
        self.assertIn("| `!task <cerere>` |", README)
        self.assertIn("| `!update-llms` |", README)
        self.assertIn("| `!github <cerere>` |", README)
        self.assertIn("| `!version` |", README)
        # #203: sintaxa cu mențiunea botului este documentată.
        self.assertIn("`@bot !check`", README)
        # #139: MAX_OUTPUT_TOKENS e validat în cod, nu doar menționat.
        validator = (ROOT_DIR / "tests" / "check_config.py").read_text(encoding="utf-8")
        self.assertIn('"MAX_OUTPUT_TOKENS"', validator)
        self.assertIn("MIN_MAX_OUTPUT_TOKENS", validator)
        self.assertIn(f"`{WARN_MAX_OUTPUT_TOKENS}`", README)
        # #109/#111: fallback-ul agy e pe !github, nu o promisiune viitoare pe !task.
        self.assertNotIn("`agy` va fi adăugat", README)
        self.assertIn(help_cmd.HELP_TITLE, README)
        self.assertIn("🔁 Ordine fallback: OpenRouter → Groq", README)
        self.assertIn("✅ OpenRouter: OK (...)", README)
        self.assertIn(help_cmd.ROLE_TITLE, README)
        self.assertIn(f"max. 3 bucăți de ≤ {dispatch.DISCORD_MAX_CHARS} caractere", README)

    def test_commands_readme_matches_real_register_api(self) -> None:
        # #145: exemplul și tabelul din commands/README.md trebuie să fie executabile.
        for stale in (
            "register_help(",
            "register_check(",
            "register_task(",
            "register_github(",
            "register_update_llms(",
            "`agy` urmează în",
        ):
            self.assertNotIn(stale, COMMANDS_README)

        for module in ("help", "check", "task", "github", "update_llms", "version"):
            imported = importlib.import_module(f"commands.{module}")
            self.assertTrue(callable(getattr(imported, "register", None)))
            self.assertIn(f"from commands import {module} as {module}_cmd", COMMANDS_README)
            self.assertIn(f"{module}_cmd.register(", COMMANDS_README)

        spec = importlib.util.spec_from_file_location(
            "discord_agent_readme", ROOT_DIR / "discord-agent.py"
        )
        assert spec is not None and spec.loader is not None
        agent_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(agent_module)
        registry = agent_module.build_command_registry("", ResourceLimits(), Cooldown(0))
        for name in registry.list_names():
            self.assertIn(f"| `!{name}", README)

    def test_provider_order_and_models_match_code(self) -> None:
        self.assertEqual(fallback.PROVIDER_ORDER, ("openrouter", "groq"))
        self.assertIn('PROVIDER_ORDER = ("openrouter", "groq")', README)
        self.assertIn(OPENROUTER_MODEL, README)
        self.assertIn(GROQ_MODEL, README)
        for model in (*DEFAULT_FREE_MODELS, *DEFAULT_FALLBACK_MODELS):
            self.assertIn(model, README)
        self.assertIn(RATE_LIMIT_MESSAGE, README)
        self.assertIn(TIMEOUT_MESSAGE, README)

    def test_installer_options_and_config_files_are_documented(self) -> None:
        for flag in ("--non-interactive", "--renew", "--upgrade", "--version"):
            self.assertIn(flag, README)
        for filename in (
            ".env.example",
            "providers/openrouter.env.example",
            "providers/groq.env.example",
            "tests/check_config.py",
            "rol_agent.info",
            "deploy/discord-local-dispecer.service.example",
        ):
            self.assertIn(filename, README)
        for key in (
            "DISCORD_TOKEN",
            "DISCORD_CHANNEL_ID",
            "DISCORD_USER_ID",
            "COOLDOWN_SECONDS",
            "OPENROUTER_API_KEY",
            "OPENROUTER_MODEL",
            "GROQ_API_KEY",
            "GROQ_MODEL",
            "MAX_INPUT_CHARS",
            "MAX_OUTPUT_TOKENS",
            "TIMEOUT_SECONDS",
        ):
            self.assertIn(key, README)

    def test_project_metadata_matches_release(self) -> None:
        # #87: pyproject.toml nu trebuie să rămână la versiunea / descrierea veche.
        pyproject = (ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "0.1"', pyproject)
        self.assertIn("OpenRouter", pyproject)
        self.assertNotIn("Groq-only", pyproject)

    def test_systemd_uninstall_troubleshooting_and_release_checklist(self) -> None:
        for snippet in (
            "sudo systemctl status discord-local-dispecer",
            "sudo systemctl disable --now discord-local-dispecer",
            "sudo rm -f /etc/systemd/system/discord-local-dispecer.service",
            "## 🧯 Troubleshooting",
            "## ✅ Release checklist",
            "bash -n install.sh",
            "uv run python -m unittest discover -s tests -p 'test_*.py'",
        ):
            self.assertIn(snippet, README)


if __name__ == "__main__":
    unittest.main()
