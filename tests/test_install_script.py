"""Teste de gardă: install.sh nu trebuie să dubleze modulele security/*."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import tomllib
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
        role_on_disk = ROLE_FILE.read_text(encoding="utf-8") if ROLE_FILE.exists() else embedded
        self.assertTrue(role_on_disk.strip())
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

    def test_role_file_is_local_ignored_and_chmodded_600_always(self) -> None:
        # #207: rol_agent.info nu mai este urmărit de Git, ci ignorat; primește 600 chiar dacă există deja.
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn("rol_agent.info", GITIGNORE.read_text(encoding="utf-8").splitlines())
        tracked = subprocess.run(
            ["git", "-C", str(ROOT_DIR), "ls-files", "--error-unmatch", "rol_agent.info"],
            capture_output=True,
        )
        self.assertNotEqual(tracked.returncode, 0, "rol_agent.info nu trebuie să fie tracked în Git")
        self.assertIn("grep -qxF 'rol_agent.info' \"$PROJECT_DIR/.gitignore\"", content)
        self.assertIn(
            "INNER\nfi\n"
            "# Mod privat (600) chiar și pe rol existent din instalările vechi (#207); conținutul nu se suprascrie.\n"
            'chmod 600 "$PROJECT_DIR/rol_agent.info"',
            content,
        )

    def _run_guard(self, project_dir: Path) -> subprocess.CompletedProcess[str]:
        installer = INSTALL_SH.read_text(encoding="utf-8")
        fn = installer.split("assert_secrets_untracked() {", 1)[1].split("\n}\n", 1)[0]
        script = "assert_secrets_untracked() {" + fn + "\n}\nassert_secrets_untracked"
        return subprocess.run(
            ["bash", "-c", script],
            cwd=project_dir,
            env={"PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_guard_rejects_role_file_tracked_in_git(self) -> None:
        # #207: installerul refuză să ruleze dacă rol_agent.info e încă în indexul Git.
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=d, check=True)
            (d / "rol_agent.info").write_text("rol privat\n", encoding="utf-8")
            self.assertEqual(self._run_guard(d).returncode, 0)
            subprocess.run(["git", "add", "rol_agent.info"], cwd=d, check=True)
            blocked = self._run_guard(d)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("rol_agent.info", blocked.stderr)
            self.assertIn("git rm --cached rol_agent.info", blocked.stderr)

    def test_readme_role_migration_block_preserves_custom_role(self) -> None:
        # #207: blocul exact din README mută rolul în mktemp, face git pull (untrack) și îl restaurează.
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        block = next(
            part.split("```", 1)[0]
            for part in readme.split("```bash\n")[1:]
            if "rol_agent.XXXXXX" in part
        )
        git_env = {
            "PATH": "/usr/bin:/bin",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }

        def git(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["git", "-c", "commit.gpgsign=false", *args],
                cwd=cwd,
                env=git_env,
                capture_output=True,
                text=True,
                check=True,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp").mkdir()
            remote = root / "remote.git"
            seed = root / "seed"
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], env=git_env, check=True)
            subprocess.run(["git", "clone", "-q", str(remote), str(seed)], env=git_env, check=True)
            (seed / "rol_agent.info").write_text("rol implicit\n", encoding="utf-8")
            (seed / ".gitignore").write_text(".env\n", encoding="utf-8")
            git("add", "-A", cwd=seed)
            git("commit", "-qm", "base", cwd=seed)
            git("push", "-q", "origin", "main", cwd=seed)

            # Commitul care scoate rol_agent.info din tracking (ca fixul #207).
            git("rm", "-q", "--cached", "rol_agent.info", cwd=seed)
            (seed / ".gitignore").write_text(".env\nrol_agent.info\n", encoding="utf-8")
            git("add", ".gitignore", cwd=seed)
            git("commit", "-qm", "untrack role", cwd=seed)
            git("push", "-q", "origin", "main", cwd=seed)

            for custom in ("Rol personalizat dummy-01!\n", "rol implicit\n"):
                with self.subTest(custom=custom):
                    clone = root / ("clone-custom" if custom.startswith("Rol") else "clone-default")
                    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], env=git_env, check=True)
                    # Simulăm instalarea veche pe branch-ul main (un commit în urma origin/main).
                    git("reset", "-q", "--hard", "HEAD~1", cwd=clone)
                    (clone / "rol_agent.info").write_text(custom, encoding="utf-8")
                    script = "\n".join(
                        line for line in block.strip().splitlines()
                        if not line.startswith("cd ")
                    )
                    run_env = {**git_env, "TMPDIR": str(root / "tmp")}
                    r = subprocess.run(
                        ["bash", "-c", script], cwd=clone, env=run_env,
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertIn("Fast-forward", r.stdout)
                    self.assertEqual(
                        git("rev-parse", "HEAD", cwd=clone).stdout.strip(),
                        git("rev-parse", "origin/main", cwd=clone).stdout.strip(),
                    )
                    self.assertEqual(
                        (clone / "rol_agent.info").read_text(encoding="utf-8"), custom
                    )
                    self.assertEqual(
                        oct((clone / "rol_agent.info").stat().st_mode & 0o777), "0o600"
                    )
                    self.assertEqual(git("status", "--porcelain", cwd=clone).stdout.strip(), "")
                    self.assertEqual(list((root / "tmp").iterdir()), [], "backup temporar necurățat")

    def test_readme_role_migration_restores_role_when_pull_fails(self) -> None:
        # #207: dacă git pull eșuează (ex. conflict în alt fișier), rolul local rămâne pe disc intact.
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        block = next(
            part.split("```", 1)[0]
            for part in readme.split("```bash\n")[1:]
            if "rol_agent.XXXXXX" in part
        )
        git_env = {
            "PATH": "/usr/bin:/bin",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote = root / "remote.git"
            seed = root / "seed"
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], env=git_env, check=True)
            subprocess.run(["git", "clone", "-q", str(remote), str(seed)], env=git_env, check=True)
            (seed / "rol_agent.info").write_text("rol implicit\n", encoding="utf-8")
            (seed / "other.txt").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=seed, env=git_env, check=True)
            subprocess.run(
                ["git", "-c", "commit.gpgsign=false", "commit", "-qm", "base"],
                cwd=seed, env=git_env, check=True,
            )
            subprocess.run(["git", "push", "-q", "origin", "main"], cwd=seed, env=git_env, check=True)

            clone = root / "clone"
            subprocess.run(["git", "clone", "-q", str(remote), str(clone)], env=git_env, check=True)
            # Modificare locală necomisă în alt fișier, care ar fi suprascrisă de upstream → pull eșuează.
            (seed / "other.txt").write_text("v2 upstream\n", encoding="utf-8")
            subprocess.run(["git", "add", "other.txt"], cwd=seed, env=git_env, check=True)
            subprocess.run(
                ["git", "-c", "commit.gpgsign=false", "commit", "-qm", "up2"],
                cwd=seed, env=git_env, check=True,
            )
            subprocess.run(["git", "push", "-q", "origin", "main"], cwd=seed, env=git_env, check=True)
            (clone / "other.txt").write_text("v2 local necomis\n", encoding="utf-8")
            (clone / "rol_agent.info").write_text("rol meu custom\n", encoding="utf-8")

            r = subprocess.run(
                ["bash", "-c", block], cwd=clone,
                env={**git_env, "TMPDIR": str(root)}, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("git pull a eșuat", r.stderr)
            self.assertEqual((clone / "rol_agent.info").read_text(encoding="utf-8"), "rol meu custom\n")
            self.assertEqual(list(root.glob("rol_agent.*")), [], "backup temporar necurățat la eroare")

    def test_installer_never_writes_service_template_into_repo(self) -> None:
        # #206: șablonul systemd e versionat în repo; installerul nu îl mai creează local untracked.
        installer = INSTALL_SH.read_text(encoding="utf-8")
        self.assertNotIn('> "$SERVICE_TEMPLATE"', installer)
        self.assertIn("*.service", GITIGNORE.read_text(encoding="utf-8").splitlines())
        self.assertIn("!*.service.example", GITIGNORE.read_text(encoding="utf-8").splitlines())

        block = (
            installer.split("# 9. Generare șablon și fișier systemd", 1)[1]
            .split("# 11. Pre-sincronizare", 1)[0]
        )
        env = {"PATH": "/usr/bin:/bin"}
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "proj"
            (d / "deploy").mkdir(parents=True)
            subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
            script = (
                "set -euo pipefail\n"
                "umask 077\n"
                f'PROJECT_DIR="{d}"\nSERVICE_NAME="test-bridge"\nCURRENT_USER="sebi"\n'
                f'UV_DIR="{d}/.local/bin"\nUV_BIN="{d}/.local/bin/uv"\n' + block
            )
            # Fără șablon în repo: iese cu eroare și NU lasă fișier untracked în deploy/.
            r_missing = subprocess.run(
                ["bash", "-c", script], env=env, capture_output=True, text=True, check=False
            )
            self.assertNotEqual(r_missing.returncode, 0, r_missing.stdout)
            self.assertIn("deploy/discord-local-dispecer.service.example", r_missing.stderr)
            template = d / "deploy" / "discord-local-dispecer.service.example"
            self.assertFalse(template.exists(), "installerul nu trebuie să scrie șablonul local untracked")
            status = subprocess.run(
                ["git", "status", "--porcelain"], cwd=d, env=env, capture_output=True, text=True, check=True
            ).stdout
            self.assertEqual(status.strip(), "")

            # Cu șablonul versionat prezent: generează doar unit-ul local (gitignored), permisiuni 0644.
            template.write_text("[Service]\nExecStart=__UV_BIN__ __PROJECT_PATH__/discord-agent.py\n", encoding="utf-8")
            (d / ".gitignore").write_text("*.service\n!*.service.example\n", encoding="utf-8")
            r_ok = subprocess.run(
                ["bash", "-c", script], env=env, capture_output=True, text=True, check=False
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            service = d / "deploy" / "test-bridge.service"
            self.assertTrue(service.is_file())
            self.assertEqual(oct(service.stat().st_mode & 0o777), "0o644")
            self.assertEqual(
                service.read_text(encoding="utf-8"),
                f"[Service]\nExecStart={d}/.local/bin/uv {d}/discord-agent.py\n",
            )
            ignored = subprocess.run(
                ["git", "check-ignore", "-q", "deploy/test-bridge.service"], cwd=d, env=env, check=False
            )
            self.assertEqual(ignored.returncode, 0)
            not_ignored_tpl = subprocess.run(
                ["git", "check-ignore", "-q", "deploy/discord-local-dispecer.service.example"], cwd=d, env=env, check=False
            )
            self.assertNotEqual(not_ignored_tpl.returncode, 0)

    def test_readme_unified_migration_clears_both_role_and_untracked_template(self) -> None:
        # #206 + #207: blocul unic din README rezolvă simultan rol_agent.info modificat/tracked
        # și deploy/discord-local-dispecer.service.example untracked de pe un branch vechi.
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        block = next(
            part.split("```", 1)[0]
            for part in readme.split("```bash\n")[1:]
            if "rol_agent.XXXXXX" in part
        )
        self.assertIn("git ls-files --error-unmatch deploy/discord-local-dispecer.service.example", block)
        self.assertIn("git switch main && git pull --ff-only", block)
        git_env = {
            "PATH": "/usr/bin:/bin",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }

        def git(*args: str, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["git", "-c", "commit.gpgsign=false", *args],
                cwd=cwd, env=git_env, capture_output=True, text=True, check=check,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp").mkdir()
            remote = root / "remote.git"
            seed = root / "seed"
            git("init", "-q", "--bare", "-b", "main", str(remote), cwd=root)
            git("clone", "-q", str(remote), str(seed), cwd=root)
            (seed / ".gitignore").write_text(".env\n*.service\n!*.service.example\n", encoding="utf-8")
            (seed / "rol_agent.info").write_text("rol implicit\n", encoding="utf-8")
            (seed / "other.txt").write_text("base\n", encoding="utf-8")
            git("add", "-A", cwd=seed)
            git("commit", "-qm", "old-base", cwd=seed)
            git("branch", "old-branch", cwd=seed)
            git("push", "-q", "origin", "main", "old-branch", cwd=seed)

            # Commitul v0.1: scoate rol_agent.info din tracking și aduce șablonul systemd în repo.
            git("rm", "-q", "--cached", "rol_agent.info", cwd=seed)
            (seed / ".gitignore").write_text(".env\n*.service\n!*.service.example\nrol_agent.info\n", encoding="utf-8")
            (seed / "deploy").mkdir()
            (seed / "deploy" / "discord-local-dispecer.service.example").write_text(
                "OFFICIAL TEMPLATE\n", encoding="utf-8"
            )
            git("add", ".gitignore", "deploy/discord-local-dispecer.service.example", cwd=seed)
            git("commit", "-qm", "v0.1 state", cwd=seed)
            git("push", "-q", "origin", "main", cwd=seed)

            def make_old_install(name: str) -> Path:
                clone = root / name
                git("clone", "-q", "-b", "old-branch", str(remote), str(clone), cwd=root)
                (clone / "rol_agent.info").write_text("Rol personalizat dummy-01\n", encoding="utf-8")
                tpl = clone / "deploy" / "discord-local-dispecer.service.example"
                tpl.parent.mkdir(parents=True, exist_ok=True)
                tpl.write_text("LOCAL OLD TEMPLATE\n", encoding="utf-8")
                tpl.chmod(0o600)
                (clone / "deploy" / "discord-bridge.service").write_text("LOCAL UNIT\n", encoding="utf-8")
                return clone

            # 1. Succes: trece de pe branch-ul vechi pe main fără blocaje și păstrează rolul.
            clone = make_old_install("clone-ok")
            r = subprocess.run(
                ["bash", "-c", block], cwd=clone, env={**git_env, "TMPDIR": str(root / "tmp")},
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone).stdout.strip(), "main")
            self.assertEqual(git("rev-parse", "HEAD", cwd=clone).stdout.strip(),
                             git("rev-parse", "origin/main", cwd=clone).stdout.strip())
            self.assertEqual((clone / "rol_agent.info").read_text(encoding="utf-8"), "Rol personalizat dummy-01\n")
            self.assertEqual(oct((clone / "rol_agent.info").stat().st_mode & 0o777), "0o600")
            tpl = clone / "deploy" / "discord-local-dispecer.service.example"
            self.assertEqual(tpl.read_text(encoding="utf-8"), "OFFICIAL TEMPLATE\n")
            git("ls-files", "--error-unmatch", "deploy/discord-local-dispecer.service.example", cwd=clone)
            self.assertEqual((clone / "deploy" / "discord-bridge.service").read_text(encoding="utf-8"), "LOCAL UNIT\n")
            self.assertEqual(git("status", "--porcelain", cwd=clone).stdout.strip(), "")
            self.assertEqual(list((root / "tmp").iterdir()), [])

            # 2. Eșec git switch main (alt fișier urmărit are conflicte locale): restaurează ambele fișiere.
            (seed / "other.txt").write_text("remote main conflict\n", encoding="utf-8")
            git("add", "other.txt", cwd=seed)
            git("commit", "-qm", "other on main", cwd=seed)
            git("push", "-q", "origin", "main", cwd=seed)

            clone2 = make_old_install("clone-fail")
            git("fetch", "-q", "origin", cwd=clone2)
            (clone2 / "other.txt").write_text("local conflicting edit\n", encoding="utf-8")
            r_fail = subprocess.run(
                ["bash", "-c", block], cwd=clone2, env={**git_env, "TMPDIR": str(root / "tmp")},
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(r_fail.returncode, 0)
            self.assertIn("git pull a eșuat", r_fail.stderr)
            self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone2).stdout.strip(), "old-branch")
            self.assertEqual((clone2 / "rol_agent.info").read_text(encoding="utf-8"), "Rol personalizat dummy-01\n")
            tpl2 = clone2 / "deploy" / "discord-local-dispecer.service.example"
            self.assertEqual(tpl2.read_text(encoding="utf-8"), "LOCAL OLD TEMPLATE\n")
            self.assertEqual(oct(tpl2.stat().st_mode & 0o777), "0o600")
            self.assertEqual(list((root / "tmp").iterdir()), [], "backup temporar necurățat")

    def test_installer_restarts_service_after_upgrade(self) -> None:
        # #95: enable --now nu repornește un serviciu deja activ; upgrade-ul
        # trebuie să repornească procesul pe codul de pe disc (adus în prealabil cu git pull) (#210).
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('&& sudo systemctl restart "$SERVICE_NAME"; then', content)

    def test_upgrade_messages_state_current_folder_and_git_commit(self) -> None:
        # #210: installerul nu are voie să spună „cu codul nou” și nici să lase impresia că face git pull.
        installer = INSTALL_SH.read_text(encoding="utf-8")
        self.assertNotIn("cu codul nou", installer)
        self.assertIn("--upgrade nu descarcă cod de pe GitHub", installer)
        self.assertIn("git switch main && git pull --ff-only", installer)

        marker = '        && sudo systemctl restart "$SERVICE_NAME"; then\n'
        # Extragem doar partea dintre `then` și `echo "   Status:` (fără liniile Status/Loguri).
        snippet = installer.split(marker, 1)[1].split('        echo "   Status:', 1)[0]

        git_env = {
            "PATH": "/usr/bin:/bin",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }
        with tempfile.TemporaryDirectory() as tmp:
            git_dir = Path(tmp) / "repo"
            non_git_dir = Path(tmp) / "plain"
            git_dir.mkdir()
            non_git_dir.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main", str(git_dir)], env=git_env, check=True)
            subprocess.run(
                ["git", "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "init"],
                cwd=git_dir, env=git_env, check=True,
            )
            short_sha = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"], cwd=git_dir, env=git_env,
                capture_output=True, text=True, check=True,
            ).stdout.strip()

            cases = (
                (1, git_dir, ["a fost repornit cu fișierele din folderul curent", f"Git: branch main · commit {short_sha}", "nu descarcă cod de pe GitHub", "git switch main && git pull --ff-only"]),
                (1, non_git_dir, ["a fost repornit cu fișierele din folderul curent", "nu descarcă cod de pe GitHub"]),
                (0, git_dir, ["pornit cu fișierele din folderul curent", f"Git: branch main · commit {short_sha}"]),
            )
            for upgrade_flag, work, expected_parts in cases:
                with self.subTest(upgrade=upgrade_flag, cwd=str(work)):
                    r = subprocess.run(
                        ["bash", "-c", f'set -euo pipefail\nPROJECT_DIR="{work}"\nSERVICE_NAME="test-bridge"\nUPGRADE={upgrade_flag}\n' + snippet],
                        cwd=work, env=git_env, capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(r.returncode, 0, r.stderr)
                    for part in expected_parts:
                        self.assertIn(part, r.stdout)
                    self.assertNotIn("cu codul nou", r.stdout)
                    if upgrade_flag == 0:
                        self.assertNotIn("nu descarcă cod de pe GitHub", r.stdout)
                    if work == non_git_dir:
                        self.assertNotIn("Git: branch", r.stdout)

            work = non_git_dir / "cli"
            work.mkdir()
            shutil.copy2(INSTALL_SH, work / "install.sh")
            help_res = subprocess.run(
                ["bash", str(work / "install.sh"), "--help"],
                cwd=work, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=False,
            )
            self.assertEqual(help_res.returncode, 0)
            self.assertIn("upgrade: păstrează toate cheile", help_res.stdout)
            self.assertIn("NU face git pull", help_res.stdout)
            self.assertIn("git switch main && git pull --ff-only", help_res.stdout)

            readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
            self.assertIn("**Ordinea contează (#210):**", readme)
            self.assertIn("git switch main\ngit pull --ff-only\nchmod +x install.sh\n./install.sh --upgrade", readme)

    def test_installer_banner_reads_version_from_pyproject_toml(self) -> None:
        # #209: bannerul nu are versiune hardcodată; citește pyproject.toml cu fallback neutru.
        version = tomllib.loads((ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        installer = INSTALL_SH.read_text(encoding="utf-8")
        self.assertNotRegex(installer, r"Installer v\d")
        self.assertIn('sed -n \'s/^version = "\\([^"]*\\)".*/\\1/p\' "$PROJECT_DIR/pyproject.toml"', installer)

        block = (
            "# Versiunea vine din pyproject.toml"
            + installer.split("# Versiunea vine din pyproject.toml", 1)[1].split("unset INSTALLER_VERSION", 1)[0]
            + "unset INSTALLER_VERSION\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for content, expected in (
                ('[project]\nname = "x"\nversion = "0.1"\n', "🏗️  Discord Bridge — Installer v0.1"),
                ('[project]\nname = "x"\nversion = "9.9.9"\n', "🏗️  Discord Bridge — Installer v9.9.9"),
                (None, "🏗️  Discord Bridge — Installer"),
            ):
                pyproject = d / "pyproject.toml"
                if content is None:
                    pyproject.unlink(missing_ok=True)
                else:
                    pyproject.write_text(content, encoding="utf-8")
                r = subprocess.run(
                    ["bash", "-c", f'set -euo pipefail\nPROJECT_DIR="{d}"\n' + block],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.strip(), expected)

        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        self.assertTrue(readme.startswith(f"# 🤖 Discord Bridge (`v{version}`)\n"))
        self.assertIn(f"### Upgrade la `v{version}` (fără pierderea cheilor)", readme)
        self.assertIn(f"## ✅ Release checklist (`v{version}`)", readme)
        self.assertNotIn("### Upgrade de la `v0.0.2` la `v0.0.3`", readme)

    def test_systemd_unit_installed_with_0644_not_umask_0600(self) -> None:
        # #208: umask 077 nu trebuie să lase unit-ul systemd în 0600 (systemctl status/cat eșua fără sudo).
        content = INSTALL_SH.read_text(encoding="utf-8")
        self.assertIn('chmod 755 "$PROJECT_DIR/deploy"\nchmod 644 "$SERVICE_FILE"', content)
        self.assertIn(
            'sudo install -m 644 "$SERVICE_FILE" "/etc/systemd/system/${SERVICE_NAME}.service"',
            content,
        )
        self.assertIn("sudo install -m 644 $SERVICE_FILE /etc/systemd/system/", content)
        self.assertNotIn('sudo cp "$SERVICE_FILE"', content)
        self.assertNotIn("sudo cp $SERVICE_FILE", content)
        readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("sudo install -m 644 deploy/discord-local-dispecer.service /etc/systemd/system/", readme)
        self.assertNotIn("sudo cp deploy/discord-local-dispecer.service", readme)

    def test_service_permissions_block_repairs_existing_0700_dir_and_0600_file(self) -> None:
        # #208: rulează blocul real din install.sh sub umask 077, peste un deploy/ 0700 existent.
        installer = INSTALL_SH.read_text(encoding="utf-8")
        marker = '"$SERVICE_TEMPLATE" > "$SERVICE_FILE"'
        tail = installer.split(marker, 1)[1].split("# 11. Pre-sincronizare", 1)[0]
        self.assertIn('chmod 755 "$PROJECT_DIR/deploy"', tail)
        self.assertIn('chmod 644 "$SERVICE_FILE"', tail)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "proiect"
            (d / "deploy").mkdir(parents=True)
            template = d / "deploy" / "discord-local-dispecer.service.example"
            service = d / "deploy" / "test-bridge.service"
            template.write_text("[Service]\nExecStart=/bin/true\n", encoding="utf-8")
            script = (
                "set -euo pipefail\n"
                f"umask 077\n"
                f'PROJECT_DIR="{d}"\n'
                f'chmod 700 "{d / "deploy"}"\n'
                f'SERVICE_TEMPLATE="{template}"\nSERVICE_FILE="{service}"\n'
                f'cat "$SERVICE_TEMPLATE" > "$SERVICE_FILE"\n'
                + tail
            )
            r = subprocess.run(
                ["bash", "-c", script], capture_output=True, text=True, check=False
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(oct(service.stat().st_mode & 0o777), "0o644")
            self.assertEqual(oct((d / "deploy").stat().st_mode & 0o777), "0o755")
            self.assertEqual(service.read_text(encoding="utf-8"), template.read_text(encoding="utf-8"))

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
