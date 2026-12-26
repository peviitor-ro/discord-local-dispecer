"""Teste de gardă: install.sh nu trebuie să dubleze modulele security/*."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
INSTALL_SH = ROOT_DIR / "install.sh"
GITIGNORE = ROOT_DIR / ".gitignore"
ROLE_FILE = ROOT_DIR / "rol_agent.info"
CI_WORKFLOW = ROOT_DIR / ".github" / "workflows" / "ci.yml"


class InstallScriptTests(unittest.TestCase):
    def test_install_script_does_not_embed_security_modules(self) -> None:
        content = INSTALL_SH.read_text(encoding="utf-8")
        # Sursa de adevăr pentru security/* este în repo; installer-ul doar verifică prezența.
        self.assertNotIn('cat << \'INNER\' > "$PROJECT_DIR/security/env.py"', content)
        self.assertNotIn('cat << \'INNER\' > "$PROJECT_DIR/security/allowlist.py"', content)
        self.assertNotIn('cat << \'INNER\' > "$PROJECT_DIR/security/redaction.py"', content)
        self.assertNotIn("def read_env_values(", content)
        self.assertNotIn("class SecretRegistry", content)

    def test_install_script_checks_required_security_files(self) -> None:
        content = INSTALL_SH.read_text(encoding="utf-8")
        for required in (
            "discord-agent.py",
            "security/env.py",
            "security/allowlist.py",
            "security/redaction.py",
            "security/resource_guards.py",
            "providers/groq.py",
            "commands/dispatch.py",
        ):
            self.assertIn(required, content)
        self.assertIn("mkdir -p \"$PROJECT_DIR/security\"", content)
        self.assertIn("touch \"$PROJECT_DIR/security/__init__.py\"", content)

    def test_install_script_does_not_embed_discord_agent_stub(self) -> None:
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertNotIn('cat << \'INNER\' > "$PROJECT_DIR/discord-agent.py"', content)
        self.assertNotIn("următoarele brick-uri", content)

    def test_install_script_starts_systemd_only_in_interactive_mode(self) -> None:
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('sudo systemctl enable --now "$SERVICE_NAME"', content)
        self.assertIn('if [ "$INTERACTIVE" -eq 1 ]; then', content)
        # Modul non-interactiv (smoke-test/CI) nu atinge systemd-ul sistemului.
        self.assertIn('echo "   Sau activează manual:"', content)

    def test_gitignore_and_installer_are_in_sync(self) -> None:
        installer = INSTALL_SH.read_text(encoding="utf-8")
        start = 'if [ ! -f "$PROJECT_DIR/.gitignore" ]; then\ncat << \'INNER\' > "$PROJECT_DIR/.gitignore"\n'
        end = "\nINNER\nfi"
        embedded = installer.split(start, 1)[1].split(end, 1)[0]
        self.assertEqual(GITIGNORE.read_text(encoding="utf-8"), embedded + "\n")
        # uv poate regenera local uv.lock; e ignorat, nu urmărit de Git.
        self.assertIn("uv.lock", GITIGNORE.read_text(encoding="utf-8"))

    def test_version_switch_applies_full_tag_and_runs_installer(self) -> None:
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('git -C "$PROJECT_DIR" archive "$target"', content)
        self.assertIn('cp -a "$tree/." "$PROJECT_DIR/"', content)
        self.assertIn('exec bash "$PROJECT_DIR/install.sh"', content)
        # Installerul e rulat pentru toate țintele, nu doar pentru latest (#43).
        self.assertNotIn('if [ "$target" = "latest" ]; then\n        echo "🔄 Rulare automată', content)

    def test_unittest_output_hides_expected_logger_noise(self) -> None:
        content = INSTALL_SH.read_text(encoding="utf-8")
        # #50: liniile de log ale testelor nu trebuie să pară erori de instalare,
        # dar redactarea secretelor și codul de ieșire al unittest rămân active.
        self.assertIn("unittest discover -s tests -p 'test_*.py') 2>&1 \\\n        | redact_stream \\\n        | awk '!/(DEBUG|INFO|WARNING|ERROR|CRITICAL):[A-Za-z0-9_.]+:/'", content)

    def test_role_default_and_guided_prompt_are_in_sync(self) -> None:
        installer = INSTALL_SH.read_text(encoding="utf-8")
        # #62: defaultul din installer și rol_agent.info din repo rămân identice;
        # promptul interactiv e condiționat de instalare nouă / --renew (idempotență).
        start = "cat << 'INNER' > \"$PROJECT_DIR/rol_agent.info\"\n"
        embedded = installer.split(start, 1)[1].split("\nINNER", 1)[0]
        self.assertEqual(ROLE_FILE.read_text(encoding="utf-8").strip(), embedded.strip())
        self.assertIn(
            'if [ "$FORCE_RENEW" -eq 1 ] || [ "$FRESH_INSTALL" -eq 1 ] '
            '|| [ "$ROLE_PROMPT_NEEDED" -eq 1 ]; then',
            installer,
        )
        self.assertIn('printf \'%s\\n\' "$role_value" > "$PROJECT_DIR/rol_agent.info"', installer)

    def test_ci_workflow_covers_tests_syntax_and_smoke(self) -> None:
        content = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("uv run python -m unittest discover -s tests -p 'test_*.py'", content)
        self.assertIn("bash -n install.sh", content)
        self.assertIn("./install.sh --non-interactive", content)


if __name__ == "__main__":
    unittest.main()
