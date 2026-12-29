"""Teste de gardă: install.sh nu trebuie să dubleze modulele security/*."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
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
            "providers/base.py",
            "providers/openrouter.py",
            "providers/fallback.py",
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

    def test_version_switch_latest_fetches_full_tree(self) -> None:
        # #131: --version=latest trebuie să aducă arborele complet de pe main,
        # nu doar install.sh/README.md/LICENSE.
        content = INSTALL_SH.read_text(encoding="utf-8")
        fn = content.split("switch_version() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("codeload.github.com/peviitor-ro/discord-local-dispecer/tar.gz/refs/heads/main", fn)
        self.assertIn('tar -xzf "$tmpdir/src.tar.gz" -C "$tree" --strip-components=1', fn)
        self.assertNotIn("raw.githubusercontent.com", fn)
        for required in (
            "commands/task.py", "commands/github.py", "commands/update_llms.py",
            "commands/version.py",
            "tools/__init__.py", "tools/github.py", "tools/age.py",
        ):
            self.assertIn(required, content)

    def test_version_switch_flag_compatibility(self) -> None:
        # #185: --renew/--upgrade sunt incompatibile cu --version chiar și cu --yes;
        # --non-interactive e permis doar cu --yes și se propagă la installerul țintă.
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('exec bash "$PROJECT_DIR/install.sh" --non-interactive', content)
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("incompatibil cu `--renew` și `--upgrade` chiar și cu `--yes`", readme)

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            shutil.copy2(INSTALL_SH, work / "install.sh")
            subprocess.run(["git", "init", "-q", str(work)], check=True)

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    ["bash", str(work / "install.sh"), *args],
                    cwd=work,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )

            for extra in ("--renew", "--upgrade"):
                for yes in ([], ["--yes"]):
                    res = run("--version=v0.1", extra, *yes)
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertIn("incompatibil cu --renew / --upgrade", res.stderr)
                    # Comportament identic și în TTY (nu depinde de verificarea TTY de după).
            self.assertIn("inclusiv cu --yes", run("--version=v0.1", "--upgrade", "--yes").stderr)

            # Fără --yes: --non-interactive e respins explicit.
            res = run("--version=v0.1", "--non-interactive")
            self.assertEqual(res.returncode, 2)
            self.assertIn("--non-interactive fără --yes", res.stderr)

            # Cu --non-interactive --yes trece de validarea flag-urilor (ajunge la validarea țintei,
            # care eșuează offline pe o țintă invalidă, înainte de orice descărcare/ștergere).
            res = run("--version=not-a-version", "--non-interactive", "--yes")
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("Versiune necunoscută: 'not-a-version'", res.stderr)
            self.assertTrue((work / "install.sh").is_file())

    def test_version_space_syntax_and_upgrade_text(self) -> None:
        # #199: --version acceptă atât --version=<valoare>, cât și --version <valoare> din help;
        # textele de --upgrade nu mai sunt legate de v0.0.2 → v0.0.3.
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('echo "⬆️  Upgrade: păstrez toate cheile existente; întreb doar OPENROUTER_API_KEY."', content)
        self.assertNotIn("Upgrade v0.0.2", content)

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            shutil.copy2(INSTALL_SH, work / "install.sh")
            subprocess.run(["git", "init", "-q", str(work)], check=True)

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    ["bash", str(work / "install.sh"), *args],
                    cwd=work,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )

            help_res = run("--help")
            self.assertEqual(help_res.returncode, 0)
            self.assertIn("--version <vX.Y[.Z]|latest>", help_res.stdout)
            self.assertIn("upgrade: păstrează toate cheile", help_res.stdout)
            self.assertNotIn("upgrade de la v0.0.2", help_res.stdout)

            # Forma cu spațiu consumă valoarea (ajunge la validarea țintei, offline, fără efecte pe disc).
            for args in (
                ("--version", "not-a-version", "--yes"),
                ("--version=not-a-version", "--yes"),
                ("-version", "not-a-version", "--yes"),
            ):
                res = run(*args)
                self.assertEqual(res.returncode, 1, (args, res.stderr))
                self.assertIn("Versiune necunoscută: 'not-a-version'", res.stderr)
                self.assertNotIn("Opțiune necunoscută", res.stderr)

            # Valoarea nu înghite următorul flag și nici nu rămâne neparsată ca argument necunoscut.
            res = run("--version", "--yes")
            self.assertEqual(res.returncode, 2)
            self.assertIn("necesită o valoare", res.stderr)
            res = run("--version", "latest", "--non-interactive")
            self.assertEqual(res.returncode, 2)
            self.assertIn("--non-interactive fără --yes", res.stderr)
            self.assertNotIn("Opțiune necunoscută", res.stderr)
            self.assertTrue((work / "install.sh").is_file())

    def test_version_switch_accepts_any_semver_tag(self) -> None:
        # #84 + #99: acceptă atât vX.Y.Z (ex. v0.0.3), cât și vX.Y (ex. v0.1).
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('elif [[ "$target" =~ ^v[0-9]+\\.[0-9]+(\\.[0-9]+)?$ ]]; then', content)
        self.assertIn('<vX.Y[.Z]|latest>', content)
        self.assertIn("--version=v0.1", (ROOT_DIR / "README.md").read_text(encoding="utf-8"))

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
        # Sursa de adevăr e rolul din HEAD: o instalare cu rol personalizat îl păstrează.
        tracked = subprocess.run(
            ["git", "-C", str(ROOT_DIR), "show", "HEAD:rol_agent.info"],
            capture_output=True,
            text=True,
            check=False,
        )
        if tracked.returncode == 0:
            self.assertEqual(tracked.stdout.strip(), embedded.strip())
        else:
            self.assertIn("Ești un asistent tehnic senior", embedded)
        self.assertTrue(ROLE_FILE.read_text(encoding="utf-8").strip())
        self.assertIn(
            'if [ "$FORCE_RENEW" -eq 1 ] || [ "$FRESH_INSTALL" -eq 1 ] '
            '|| [ "$ROLE_PROMPT_NEEDED" -eq 1 ]; then',
            installer,
        )
        self.assertIn('printf \'%s\\n\' "$role_value" > "$PROJECT_DIR/rol_agent.info"', installer)

    def test_upgrade_is_non_disruptive_and_only_prompts_openrouter_key(self) -> None:
        installer = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn("--upgrade)", installer)
        self.assertIn('if [ "$UPGRADE" -eq 1 ] && [ "$INTERACTIVE" -ne 1 ]; then', installer)
        # În ramura --upgrade se cere DOAR OPENROUTER_API_KEY; restul fișierelor nu se suprascriu.
        start = '    if [ "$UPGRADE" -eq 1 ]; then\n'
        upgrade_block = installer.split(start, 1)[1].split("\n    else\n", 1)[0]
        self.assertIn('prompt_secret "OPENROUTER_API_KEY" "$OPENROUTER_ENV_FILE"', upgrade_block)
        self.assertNotIn('prompt_secret "DISCORD_TOKEN"', upgrade_block)
        self.assertNotIn('prompt_secret "GROQ_API_KEY"', upgrade_block)
        self.assertNotIn("rol_agent.info", upgrade_block)
        for key in ("$MAIN_ENV_FILE", "$GROQ_ENV_FILE", "$OPENROUTER_ENV_FILE"):
            self.assertIn(f'[ -f "{key}" ] ||', installer)
        self.assertIn("s/sk-or-v1-[A-Za-z0-9_-]{20,}/***[BLOCKED_CREDENTIAL]***/g", installer)
        self.assertIn("_SECRET_OPENROUTER_API_KEY", installer)
        self.assertIn(".env providers/groq.env providers/openrouter.env", installer)

    def test_ci_workflow_covers_tests_syntax_and_smoke(self) -> None:
        content = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("uv run python -m unittest discover -s tests -p 'test_*.py'", content)
        self.assertIn("bash -n install.sh", content)
        self.assertIn("./install.sh --non-interactive", content)
        # #88: smoke-ul verifică și bootstrap-ul OpenRouter.
        for f in ("providers/openrouter.env", "providers/openrouter.env.example",
                  "deploy/discord-local-dispecer.service.example"):
            self.assertIn(f, content)

    def test_installer_restarts_service_after_upgrade(self) -> None:
        # #95: enable --now nu repornește un serviciu deja activ; upgrade-ul
        # trebuie să încarce codul nou fără reboot manual.
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('&& sudo systemctl restart "$SERVICE_NAME"; then', content)

    def test_agy_is_detected_and_auto_installed_locally(self) -> None:
        # #109: agy (Antigravity CLI) e verificat și instalat local dacă lipsește,
        # fără sudo și fără automatizarea login-ului; --non-interactive rămâne determinist.
        installer = INSTALL_SH.read_text(encoding="utf-8")
        fn = installer.split("ensure_agy() {", 1)[1].split("\n}\nensure_agy", 1)[0]
        self.assertIn('AGY_INSTALL_URL="https://antigravity.google/cli/install.sh"', installer)
        self.assertIn("command -v agy >/dev/null 2>&1", fn)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', fn)
        self.assertIn('curl -fsSL "$AGY_INSTALL_URL"', fn)
        self.assertIn('if ! agy_script="$(curl -fsSL "$AGY_INSTALL_URL"', fn)
        self.assertIn('if [ "$NON_INTERACTIVE" -eq 1 ]; then', fn)
        self.assertIn("agy login             → deschide browserul pentru login Google", installer)
        self.assertIn("agy login --status", installer)
        self.assertIn("gh auth login         → GitHub device flow", installer)
        self.assertIn("într-un terminal nou, separat", installer)
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("https://antigravity.google/cli/install.sh", readme)
        self.assertIn("agy login --no-browser", readme)
        self.assertIn("`agy`", readme)

    def test_coding_cli_auto_install_is_slim_and_credential_free(self) -> None:
        # #104: OpenCode + Kilo detectați și auto-instalați local (binar standalone,
        # fără Node.js/credentiale); --non-interactive rămâne determinist.
        installer = INSTALL_SH.read_text(encoding="utf-8")
        fn = installer.split("ensure_coding_cli() {", 1)[1].split("\n}\n\nensure_opencode", 1)[0]
        self.assertIn('OPENCODE_INSTALL_URL="https://opencode.ai/v2/install"', installer)
        self.assertIn('KILO_INSTALL_URL="https://kilo.ai/cli/install"', installer)
        self.assertIn('"$HOME/.opencode/bin"', installer)
        self.assertIn('"$HOME/.kilo/bin"', installer)
        self.assertIn('if [ "$NON_INTERACTIVE" -eq 1 ]; then', fn)
        self.assertIn("command -v tar", fn)
        self.assertIn('curl -fsSL "$url"', fn)
        self.assertIn('if ! script="$(curl -fsSL "$url"', fn)
        self.assertIn('"model": "opencode/big-pickle"', installer)
        self.assertIn('! grep -q \'"model"\' "$OPENCODE_CONFIG"', installer)
        self.assertNotIn("kilo.jsonc", installer)
        for forbidden in ("npm install", "bun install", "pnpm", "kilo account login", "/connect", "OPENCODE_API_KEY"):
            self.assertNotIn(forbidden, installer)
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("https://opencode.ai/v2/install", readme)
        self.assertIn("https://kilo.ai/cli/install", readme)
        self.assertIn("fără Node.js", readme)


if __name__ == "__main__":
    unittest.main()
