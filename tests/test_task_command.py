"""Teste pentru !task + tool-uri GitHub + fallback Kilo (#107, #108), fără rețea."""

from __future__ import annotations

import importlib.util
import io
import logging
import os
import sys
import unittest
from pathlib import Path

from commands.dispatch import split_for_discord
from commands.registry import CommandRegistry
from commands.task import (
    ROOT_DIR,
    TASK_CHAIN,
    TASK_INSTRUCTIONS,
    build_task_prompt,
    find_cli,
    find_opencode,
    load_task_chain,
    register as register_task,
    run_kilo,
    run_opencode,
    run_task_chain,
    task_env,
)
from providers.base import ProviderResponse
from security.config import DEFAULT_TASK_PROVIDERS, parse_provider_list
from security.redaction import REDACTED, SecretRegistry, friendly_error_message
from security.resource_guards import RATE_LIMIT_MESSAGE, Cooldown, ResourceLimits
from tools.github import (
    commit_push_commands,
    issue_comment_args,
    issue_create_args,
    pr_create_args,
    repo_clone_args,
    repo_create_args,
    resolve_cwd,
    run_actions,
    run_argv,
)
from tools import github as github_tool

FAKE_KEY = "gsk_FAKEKEY123456789012345678901234567890"

_SPEC = importlib.util.spec_from_file_location(
    "discord_agent_task", ROOT_DIR / "discord-agent.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_discord_agent = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_discord_agent)


class GitHubToolsTests(unittest.IsolatedAsyncioTestCase):
    def test_builders_use_argv_without_shell(self) -> None:
        self.assertEqual(
            issue_create_args("Titlu", "Corp", repo="peviitor-ro/demo"),
            ("gh", "issue", "create", "--title", "Titlu", "--body", "Corp",
             "--repo", "peviitor-ro/demo"),
        )
        self.assertEqual(
            issue_comment_args(12, "Comentariu"),
            ("gh", "issue", "comment", "12", "--body", "Comentariu"),
        )
        self.assertEqual(
            pr_create_args("PR", "Corp", base="main", head="fix"),
            ("gh", "pr", "create", "--title", "PR", "--body", "Corp",
             "--base", "main", "--head", "fix"),
        )
        self.assertEqual(
            repo_clone_args("peviitor-ro/demo", "work/demo"),
            ("git", "clone", "https://github.com/peviitor-ro/demo.git", "work/demo"),
        )
        self.assertEqual(
            repo_create_args("demo-nou", private=True),
            ("gh", "repo", "create", "demo-nou", "--private"),
        )

    def test_commit_push_is_scoped_to_project(self) -> None:
        actions = commit_push_commands("fix: x", ["commands/task.py", "tools/github.py"])
        self.assertEqual(
            actions,
            (
                ("git", "add", "--", "commands/task.py", "tools/github.py"),
                ("git", "commit", "-m", "fix: x", "--", "commands/task.py", "tools/github.py"),
                ("git", "push", "origin"),
            ),
        )
        for bad in ("../secret", "/etc/passwd", "a/../../outside"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                commit_push_commands("msg", [bad])
        with self.assertRaises(ValueError):
            commit_push_commands("msg", [])
        with self.assertRaises(ValueError):
            issue_create_args("  ", "corp")
        with self.assertRaises(ValueError):
            issue_comment_args("-1", "corp")
        with self.assertRaises(ValueError):
            pr_create_args("t", "b", base="main; rm -rf /")
        for bad_repo in ("owner/name;rm -rf /", "../outside", "/etc/passwd", "-x/y"):
            with self.subTest(bad_repo=bad_repo), self.assertRaises(ValueError):
                repo_clone_args(bad_repo, "work/demo")
        for bad_dest in ("../outside", "/tmp/x", ".", ""):
            with self.subTest(bad_dest=bad_dest), self.assertRaises(ValueError):
                repo_clone_args("owner/name", bad_dest)
        for bad_name in ("-repo", ".hidden", "a;rm -rf /", "  "):
            with self.subTest(bad_name=bad_name), self.assertRaises(ValueError):
                repo_create_args(bad_name)

    def test_cli_rejects_invalid_input_without_calling_gh(self) -> None:
        import subprocess

        proc = subprocess.run(
            [sys.executable, str(ROOT_DIR / "tools" / "github.py"),
             "issue-create", "--title", "  ", "--body", "corp"],
            cwd=ROOT_DIR, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("title", proc.stdout)

        for args in (("repo-clone", "--repo", "owner/name", "--dest", "../escape"),
                     ("repo-create", "--name=-bad")):
            with self.subTest(args=args):
                proc = subprocess.run(
                    [sys.executable, str(ROOT_DIR / "tools" / "github.py"), *args],
                    cwd=ROOT_DIR, capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 2)
                self.assertIn("⚠️", proc.stdout)

    def test_resolve_cwd_scopes_to_existing_subfolder(self) -> None:
        import io
        import tempfile
        from contextlib import redirect_stdout
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clone = root / "work" / "demo"
            clone.mkdir(parents=True)
            self.assertEqual(resolve_cwd(None, root=root), root.resolve())
            self.assertEqual(resolve_cwd("work/demo", root=root), clone.resolve())
            for bad in ("../escape", str(root / "work"), ".", "missing", "  "):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    resolve_cwd(bad, root=root)

            seen: dict[str, object] = {}

            async def fake_run_actions(actions, *, cwd, secrets, timeout=60.0):
                seen["cwd"] = cwd
                seen["actions"] = actions
                return type("R", (), {"ok": True, "output": "OK"})()

            with patch("tools.github.run_actions", side_effect=fake_run_actions), redirect_stdout(io.StringIO()):
                code = github_tool.main(
                    ["commit-push", "--message", "fix", "--path", "README.md",
                     "--cwd", "work/demo"],
                    root=root,
                )
            self.assertEqual(code, 0)
            self.assertEqual(seen["cwd"], clone.resolve())
            self.assertEqual(seen["actions"], (
                ("git", "add", "--", "README.md"),
                ("git", "commit", "-m", "fix", "--", "README.md"),
                ("git", "push", "origin"),
            ))

            with patch("tools.github.run_actions", side_effect=fake_run_actions), redirect_stdout(io.StringIO()):
                code = github_tool.main(
                    ["pr-create", "--title", "T", "--body", "B", "--cwd", "work/demo"],
                    root=root,
                )
            self.assertEqual(code, 0)
            self.assertEqual(seen["cwd"], clone.resolve())

    async def test_run_argv_returns_redacted_output_and_handles_failure(self) -> None:
        secrets = SecretRegistry([FAKE_KEY])
        ok = await run_argv(
            (sys.executable, "-c", f"print('gh OK {FAKE_KEY}')"),
            secrets=secrets,
        )
        self.assertTrue(ok.ok)
        self.assertIn(REDACTED, ok.output)
        self.assertNotIn(FAKE_KEY, ok.output)

        failed = await run_argv(
            (sys.executable, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(1)"),
        )
        self.assertFalse(failed.ok)
        self.assertIn("boom", failed.output)

        missing = await run_argv(("comanda-inexistenta-xyz",))
        self.assertFalse(missing.ok)
        self.assertEqual(missing.output, friendly_error_message())

        seq = await run_actions(
            (
                (sys.executable, "-c", "print('pas1')"),
                (sys.executable, "-c", "import sys; sys.exit(1)"),
                (sys.executable, "-c", "print('pas3')"),
            )
        )
        self.assertFalse(seq.ok)
        self.assertNotIn("pas3", seq.output)


class TaskCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_task_command")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))
        self.cooldown = Cooldown(2.0)
        self.limits = ResourceLimits()
        self.secrets = SecretRegistry([FAKE_KEY])
        self.registry = CommandRegistry()

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    def _register(self, provider_call) -> None:
        register_task(
            self.registry,
            role_text="Rol de test.",
            provider_call=provider_call,
            cooldown=self.cooldown,
            limits=self.limits,
            secrets=self.secrets,
            logger=self.logger,
        )

    def test_prompt_includes_role_tool_instructions_and_is_truncated(self) -> None:
        prompt = build_task_prompt("x" * 50, "Rol de test.", max_input_chars=20)
        self.assertIn("Rol de test.", prompt)
        self.assertIn(TASK_INSTRUCTIONS, prompt)
        self.assertIn("x" * 20, prompt)
        self.assertNotIn("x" * 21, prompt)
        self.assertIn("tools/github.py", prompt)

    def test_prompt_redacts_role_secrets(self) -> None:
        role = f"Rol cu cheie {FAKE_KEY} și ghp_0123456789abcdefghijklmnopqrstuvwxyz"
        prompt = build_task_prompt("cerere", role, secrets=self.secrets)
        self.assertNotIn(FAKE_KEY, prompt)
        self.assertNotIn("ghp_0123456789abcdefghijklmnopqrstuvwxyz", prompt)
        self.assertIn(REDACTED, prompt)

    def test_env_keeps_cache_inside_project_for_readonly_home(self) -> None:
        env = task_env()
        self.assertEqual(env["XDG_CACHE_HOME"], str(ROOT_DIR / ".opencode-cache"))
        self.assertEqual(env["XDG_DATA_HOME"], str(ROOT_DIR / ".opencode-data"))
        self.assertIn(str(Path.home() / ".opencode" / "bin"), env["PATH"])

    def test_task_env_uses_allowlist_and_not_os_environ_copy(self) -> None:
        # #142: subprocessele CLI nu moștenesc tokeni / variabile nesecurizate.
        import subprocess
        from unittest.mock import patch

        with patch.dict(
            os.environ,
            {"GH_TOKEN": "ghp_FAKE1234567890", "UNRELATED_SECRET": "super-secret", "LC_MESSAGES": "C"},
        ):
            env = task_env()
            self.assertNotIn("GH_TOKEN", env)
            self.assertNotIn("UNRELATED_SECRET", env)
            self.assertEqual(env.get("LC_MESSAGES"), "C")
            self.assertIn("PATH", env)
            self.assertIn("XDG_CACHE_HOME", env)
            child_env = subprocess.check_output(
                [sys.executable, "-c", "import os; print(sorted(os.environ))"],
                env=env,
                text=True,
            )
        self.assertNotIn("GH_TOKEN", child_env)
        self.assertNotIn("UNRELATED_SECRET", child_env)
        self.assertIn("XDG_CACHE_HOME", child_env)

    async def test_task_routes_prompt_and_redacts_output(self) -> None:
        seen: list[str] = []

        async def fake_opencode(prompt: str) -> ProviderResponse:
            seen.append(prompt)
            return ProviderResponse(ok=True, text=f"gata {FAKE_KEY}", provider="opencode")

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        self.assertIsNotNone(cmd)
        reply = await cmd.handler("!task creează un issue")
        self.assertEqual(len(seen), 1)
        self.assertIn("Rol de test.", seen[0])
        self.assertIn("Cerere: creează un issue", seen[0])
        self.assertIn(REDACTED, reply)
        self.assertNotIn(FAKE_KEY, reply)

    async def test_task_empty_returns_usage_without_calling_provider(self) -> None:
        called = False

        async def fake_opencode(prompt: str) -> ProviderResponse:
            nonlocal called
            called = True
            return ProviderResponse(ok=True, text="x")

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        assert cmd is not None
        reply = await cmd.handler("!task")
        self.assertIn("!task <cerere>", reply)
        self.assertFalse(called)

    async def test_task_empty_prompt_respects_cooldown(self) -> None:
        # #138: prompt gol nu ocolește cooldown-ul prin returnare timpurie.
        async def fake_opencode(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=True, text="nu trebuie apelat")

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        assert cmd is not None
        self.assertIn("!task <cerere>", await cmd.handler("!task"))
        self.assertEqual(await cmd.handler("!task altceva"), "")

    async def test_task_cooldown_blocks_second_call(self) -> None:
        calls = 0

        async def fake_opencode(prompt: str) -> ProviderResponse:
            nonlocal calls
            calls += 1
            return ProviderResponse(ok=True, text="ok")

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        assert cmd is not None
        self.assertNotEqual(await cmd.handler("!task prima"), "")
        self.assertEqual(await cmd.handler("!task a doua"), "")
        self.assertEqual(calls, 1)

    async def test_task_rate_limit_becomes_safe_message_for_future_fallback(self) -> None:
        async def fake_opencode(prompt: str) -> ProviderResponse:
            return ProviderResponse(ok=False, error="daily limit reached", status_code=429)

        self._register(fake_opencode)
        cmd = self.registry.get("task")
        assert cmd is not None
        reply = await cmd.handler("!task ceva")
        self.assertEqual(reply, RATE_LIMIT_MESSAGE)
        for chunk in split_for_discord(reply):
            self.assertLessEqual(len(chunk), 1900)

    async def test_run_opencode_detects_daily_limit_and_redacts_output(self) -> None:
        from unittest.mock import patch

        class FakeProc:
            def __init__(self, out: bytes, code: int) -> None:
                self.out = out
                self.returncode = code

            async def communicate(self):
                return self.out, b""

        import commands.task as task_module

        with patch.object(task_module, "find_opencode", return_value="opencode-stub"):
            with patch.object(
                task_module.asyncio,
                "create_subprocess_exec",
                side_effect=lambda *a, **kw: FakeProc(f"done {FAKE_KEY}".encode(), 0),
            ):
                ok = await run_opencode("prompt", secrets=self.secrets)
                self.assertTrue(ok.ok)
                self.assertIn(REDACTED, ok.text)
                self.assertNotIn(FAKE_KEY, ok.text)
                self.assertEqual(ok.provider, "opencode")

            with patch.object(
                task_module.asyncio,
                "create_subprocess_exec",
                side_effect=lambda *a, **kw: FakeProc(b"Error: daily limit reached", 1),
            ):
                limited = await run_opencode("prompt", secrets=self.secrets)
                self.assertFalse(limited.ok)
                self.assertEqual(limited.status_code, 429)

    async def test_run_opencode_missing_binary_is_non_blocking(self) -> None:
        original = find_opencode
        try:
            import commands.task as task_module

            task_module.find_opencode = lambda: None  # type: ignore[assignment]
            response = await run_opencode("prompt", secrets=self.secrets)
            self.assertFalse(response.ok)
            self.assertEqual(response.error, "opencode nu este instalat")
        finally:
            import commands.task as task_module

            task_module.find_opencode = original  # type: ignore[assignment]

    def test_registry_includes_task_with_help_description(self) -> None:
        registry = _discord_agent.build_command_registry(
            "Rol", self.limits, self.cooldown,
            provider_call=lambda prompt: None,  # type: ignore[arg-type]
        )
        self.assertIn("task", registry.list_names())
        cmd = registry.get("task")
        assert cmd is not None
        self.assertIn("OpenCode", cmd.description)
        self.assertIn("Kilo", cmd.description)
        self.assertIn("!task —", "\n".join(registry.list_descriptions()))


class TaskFallbackChainTests(unittest.IsolatedAsyncioTestCase):
    """#108: OpenCode → Kilo la limită zilnică, aceleași tool-uri GitHub."""

    def setUp(self) -> None:
        self.stream = io.StringIO()
        self.logger = logging.getLogger("test_task_fallback")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.logger.addHandler(logging.StreamHandler(self.stream))
        self.cooldown = Cooldown(2.0)
        self.limits = ResourceLimits()
        self.secrets = SecretRegistry([FAKE_KEY])

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    def test_chain_order_and_cli_detection(self) -> None:
        self.assertEqual(TASK_CHAIN, ("opencode", "kilo"))
        found = find_cli("opencode")
        if found is not None:
            self.assertIn("opencode", str(found))
        found = find_cli("kilo")
        if found is not None:
            self.assertIn("kilo", str(found))

    async def test_falls_back_to_kilo_on_opencode_daily_limit(self) -> None:
        from unittest.mock import AsyncMock, patch

        import commands.task as task_module

        limited = ProviderResponse(ok=False, error="rate-limit", status_code=429)
        ok_kilo = ProviderResponse(ok=True, text="kilo OK", provider="kilo")
        with patch.object(task_module, "run_opencode", AsyncMock(return_value=limited)) as oc, \
             patch.object(task_module, "run_kilo", AsyncMock(return_value=ok_kilo)) as ki:
            result = await run_task_chain("prompt", secrets=self.secrets, logger=self.logger)

        oc.assert_awaited_once_with(
            "prompt", timeout=task_module.TASK_TIMEOUT_SECONDS,
            cwd=ROOT_DIR, env=None, secrets=self.secrets,
        )
        ki.assert_awaited_once()
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "kilo")
        self.assertEqual(result.text, "kilo OK")

    async def test_no_fallback_when_opencode_succeeds_or_fails_non_rate_limit(self) -> None:
        from unittest.mock import AsyncMock, patch

        import commands.task as task_module

        success = ProviderResponse(ok=True, text="gata", provider="opencode")
        with patch.object(task_module, "run_opencode", AsyncMock(return_value=success)), \
             patch.object(task_module, "run_kilo", AsyncMock()) as ki:
            result = await run_task_chain("prompt", secrets=self.secrets)
            self.assertTrue(result.ok)
            ki.assert_not_awaited()

        broken = ProviderResponse(ok=False, error="eroare de compilare")
        with patch.object(task_module, "run_opencode", AsyncMock(return_value=broken)), \
             patch.object(task_module, "run_kilo", AsyncMock()) as ki:
            result = await run_task_chain("prompt", secrets=self.secrets)
            self.assertFalse(result.ok)
            self.assertEqual(result.error, "eroare de compilare")
            ki.assert_not_awaited()

    async def test_missing_opencode_falls_through_to_kilo(self) -> None:
        from unittest.mock import AsyncMock, patch

        import commands.task as task_module

        missing = ProviderResponse(ok=False, error="opencode nu este instalat")
        ok_kilo = ProviderResponse(ok=True, text="kilo", provider="kilo")
        with patch.object(task_module, "run_opencode", AsyncMock(return_value=missing)), \
             patch.object(task_module, "run_kilo", AsyncMock(return_value=ok_kilo)):
            result = await run_task_chain("prompt", secrets=self.secrets, logger=self.logger)
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "kilo")

    async def test_both_limited_returns_safe_rate_limit_via_command(self) -> None:
        from unittest.mock import AsyncMock, patch

        import commands.task as task_module

        limited = ProviderResponse(ok=False, error="rate-limit", status_code=429)
        registry = CommandRegistry()
        register_task(
            registry,
            provider_call=run_task_chain,
            cooldown=self.cooldown,
            limits=self.limits,
            secrets=self.secrets,
            logger=self.logger,
        )
        cmd = registry.get("task")
        assert cmd is not None
        with patch.object(task_module, "run_opencode", AsyncMock(return_value=limited)) as oc, \
             patch.object(task_module, "run_kilo", AsyncMock(return_value=limited)) as ki:
            reply = await cmd.handler("!task ceva")
        self.assertEqual(reply, RATE_LIMIT_MESSAGE)
        oc.assert_awaited_once()
        ki.assert_awaited_once()

    async def test_run_kilo_invokes_kilo_run_auto_and_redacts(self) -> None:
        from unittest.mock import patch

        class FakeProc:
            returncode = 0

            async def communicate(self):
                return f"kilo gata {FAKE_KEY}".encode(), b""

        import commands.task as task_module

        argv_seen: list[tuple] = []
        async def fake_exec(*args, **kwargs):
            argv_seen.append(args)
            return FakeProc()

        with patch.object(task_module, "find_kilo", return_value="/home/sebi/.kilo/bin/kilo"), \
             patch.object(task_module.asyncio, "create_subprocess_exec", side_effect=fake_exec):
            result = await run_kilo("prompt", secrets=self.secrets)
        self.assertTrue(result.ok)
        self.assertEqual(result.provider, "kilo")
        self.assertIn(REDACTED, result.text)
        self.assertNotIn(FAKE_KEY, result.text)
        self.assertEqual(argv_seen[0][1:3], ("run", "--auto"))
        self.assertEqual(argv_seen[0][3], "prompt")


class TaskProviderConfigTests(unittest.IsolatedAsyncioTestCase):
    """#110: TASK_PROVIDERS configurabil din .env, fără a dezinstala CLI-uri."""

    def setUp(self) -> None:
        self.logger = logging.getLogger("test_task_provider_config")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False
        self.logger.handlers.clear()
        self.cooldown = Cooldown(2.0)
        self.limits = ResourceLimits()
        self.secrets = SecretRegistry([FAKE_KEY])

    def tearDown(self) -> None:
        self.logger.handlers.clear()

    def test_parse_provider_list_is_allowlisted_deduped_and_falls_back(self) -> None:
        self.assertEqual(parse_provider_list(None), DEFAULT_TASK_PROVIDERS)
        self.assertEqual(parse_provider_list("  "), DEFAULT_TASK_PROVIDERS)
        self.assertEqual(parse_provider_list("kilo,opencode"), ("kilo", "opencode"))
        self.assertEqual(parse_provider_list("OpenCode, opencode , KILO"), ("opencode", "kilo"))
        self.assertEqual(parse_provider_list("opencode"), ("opencode",))
        self.assertEqual(parse_provider_list("unknown, agy"), DEFAULT_TASK_PROVIDERS)
        self.assertEqual(parse_provider_list("opencode,unknown"), ("opencode",))

    def test_load_task_chain_reads_main_env(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("TASK_PROVIDERS=kilo\n", encoding="utf-8")
            self.assertEqual(load_task_chain(env), ("kilo",))
            self.assertEqual(load_task_chain(Path(tmp) / "missing.env"), DEFAULT_TASK_PROVIDERS)

    async def test_register_uses_configured_chain_and_explicit_override(self) -> None:
        import tempfile
        from unittest.mock import AsyncMock, patch

        import commands.task as task_module

        ok = ProviderResponse(ok=True, text="gata", provider="kilo")
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("TASK_PROVIDERS=kilo\n", encoding="utf-8")
            registry = CommandRegistry()
            register_task(
                registry,
                cooldown=self.cooldown,
                limits=self.limits,
                secrets=self.secrets,
                logger=self.logger,
                main_env=env,
            )
            cmd = registry.get("task")
            assert cmd is not None
            with patch.object(task_module, "run_task_chain", AsyncMock(return_value=ok)) as chain:
                await cmd.handler("!task ceva")
            self.assertEqual(chain.await_args.kwargs["chain"], ("kilo",))
            self.assertEqual(chain.await_args.kwargs["secrets"], self.secrets)

        registry2 = CommandRegistry()
        register_task(
            registry2,
            cooldown=Cooldown(2.0),
            limits=self.limits,
            secrets=self.secrets,
            logger=self.logger,
            chain=("opencode",),
        )
        cmd2 = registry2.get("task")
        assert cmd2 is not None
        with patch.object(task_module, "run_task_chain", AsyncMock(return_value=ok)) as chain2:
            await cmd2.handler("!task altceva")
        self.assertEqual(chain2.await_args.kwargs["chain"], ("opencode",))

    async def test_disabling_kilo_via_config_prevents_fallback(self) -> None:
        import tempfile
        from unittest.mock import AsyncMock, patch

        import commands.task as task_module

        limited = ProviderResponse(ok=False, error="rate-limit", status_code=429)
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("TASK_PROVIDERS=opencode\n", encoding="utf-8")
            registry = CommandRegistry()
            register_task(
                registry,
                cooldown=self.cooldown,
                limits=self.limits,
                secrets=self.secrets,
                logger=self.logger,
                main_env=env,
            )
            cmd = registry.get("task")
            assert cmd is not None
            with patch.object(task_module, "run_opencode", AsyncMock(return_value=limited)), \
                 patch.object(task_module, "run_kilo", AsyncMock()) as ki:
                reply = await cmd.handler("!task limită")
            self.assertEqual(reply, RATE_LIMIT_MESSAGE)
            ki.assert_not_awaited()


    async def test_timeout_kills_cli_children_in_all_three_runners(self) -> None:
        import asyncio
        import signal
        import sys
        from unittest.mock import patch

        import commands.github as github_module
        import commands.task as task_module

        created: list[asyncio.subprocess.Process] = []
        real_exec = asyncio.create_subprocess_exec

        async def spy_exec(*args, **kwargs):
            proc = await real_exec(
                sys.executable, "-c", "import time; time.sleep(5)",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            created.append(proc)
            return proc

        with patch.object(task_module.asyncio, "create_subprocess_exec", side_effect=spy_exec), \
             patch.object(task_module, "find_opencode", return_value="opencode-stub"), \
             patch.object(github_module, "find_cli", return_value="agy-stub"):
            res_agent = await run_opencode("cerere", timeout=0.2)
            res_agy = await github_module.run_agy("cerere", timeout=0.2)
            res_tool = await run_argv((sys.executable, "-c", "import time; time.sleep(5)"), timeout=0.2)

        self.assertFalse(res_agent.ok)
        self.assertFalse(res_agy.ok)
        self.assertEqual(res_agy.status_code, 408)
        self.assertFalse(res_tool.ok)
        self.assertEqual(len(created), 3)
        for proc in created:
            self.assertEqual(proc.returncode, -signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
