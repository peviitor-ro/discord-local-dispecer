"""Teste pentru tool-ul `age` (#117): argv fără shell, permisiuni, scope, redacție.

Folosește stub-uri age/age-keygen într-un director temporar: fără rețea,
fără binare age instalate, fără chei reale.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tools.age as age_tool
from commands.task import TASK_INSTRUCTIONS
from security.redaction import REDACTED, SecretRegistry

ROOT_DIR = Path(__file__).resolve().parent.parent
STUB_SCRIPT = r'''#!/usr/bin/env python3
import base64, os, pathlib, sys
log = os.environ.get("AGE_STUB_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(repr(sys.argv) + "\n")
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
if name == "age-keygen":
    if "-y" in args:
        idx = args.index("-y")
        src = pathlib.Path(args[idx + 1]) if idx + 1 < len(args) and not args[idx + 1].startswith("-") else None
        text = src.read_text(encoding="utf-8") if src else sys.stdin.read()
        pub = next((line.split(": ", 1)[-1] for line in text.splitlines() if line.startswith("# public key:")), "age1stubpub")
        print(pub)
    elif "-o" in args:
        out = pathlib.Path(args[args.index("-o") + 1])
        out.write_text("# public key: age1stubpub\nAGE-SECRET-KEY-1STUBSECRETVALUE\n", encoding="utf-8")
        print("Public key: age1stubpub")
    sys.exit(0)
data = sys.stdin.buffer.read()
if data.startswith(b"ECHO:"):
    sys.stdout.buffer.write(data[5:])
    sys.exit(0)
if "-d" in args:
    out = pathlib.Path(args[args.index("-o") + 1])
    body = data.split(b"ENC(", 1)[1].split(b")", 1)[0]
    out.write_bytes(base64.b64decode(body))
else:
    body = base64.b64encode(data)
    sys.stdout.buffer.write(b"-----BEGIN AGE ENCRYPTED FILE-----\nENC(" + body + b")\n-----END AGE ENCRYPTED FILE-----\n")
'''
FAKE_IDENTITY = "AGE-SECRET-KEY-1QQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQ"


class AgeToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.stub_log = self.root / "argv.log"
        for name in ("age", "age-keygen"):
            stub = self.bin_dir / name
            stub.write_text(STUB_SCRIPT, encoding="utf-8")
            stub.chmod(0o755)
        self.secrets = SecretRegistry()
        self.patches = [
            patch.object(age_tool, "ROOT_DIR", self.root),
            patch.object(
                age_tool,
                "find_binary",
                side_effect=lambda name: str(self.bin_dir / name),
            ),
            patch.dict("os.environ", {"AGE_STUB_LOG": str(self.stub_log)}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def _argv_log(self) -> str:
        return self.stub_log.read_text(encoding="utf-8") if self.stub_log.exists() else ""

    async def test_keygen_prints_only_pubkey_and_sets_permissions(self) -> None:
        result = await age_tool.keygen(".age/identity.txt", secrets=self.secrets)
        self.assertTrue(result.ok)
        self.assertEqual(result.output, "age1stubpub")
        self.assertNotIn("AGE-SECRET-KEY-", result.output)
        identity = self.root / ".age" / "identity.txt"
        self.assertEqual(identity.stat().st_mode & 0o777, 0o600)
        self.assertEqual(identity.parent.stat().st_mode & 0o777, 0o700)
        self.assertIn("'-o'", self._argv_log())

    async def test_keygen_does_not_overwrite_existing_identity(self) -> None:
        await age_tool.keygen(".age/identity.txt", secrets=self.secrets)
        with self.assertRaises(age_tool.AgeError):
            await age_tool.keygen(".age/identity.txt", secrets=self.secrets)

    async def test_pubkey_hides_identity(self) -> None:
        await age_tool.keygen(".age/identity.txt", secrets=self.secrets)
        result = await age_tool.pubkey(".age/identity.txt", secrets=self.secrets)
        self.assertTrue(result.ok)
        self.assertEqual(result.output, "age1stubpub")
        self.assertNotIn("AGE-SECRET-KEY-", result.output)

    async def test_encrypt_reads_stdin_not_argv_and_armors(self) -> None:
        secret = b"solr_pass=XYZ123"
        result = await age_tool.encrypt("age1stubpub", secret, secrets=self.secrets)
        self.assertTrue(result.ok)
        self.assertIn("BEGIN AGE ENCRYPTED FILE", result.output)
        self.assertNotIn("solr_pass", result.output)
        self.assertNotIn("solr_pass", self._argv_log())
        self.assertIn("'-a'", self._argv_log())
        self.assertIn("'-r', 'age1stubpub'", self._argv_log())

    async def test_decrypt_writes_0600_file_and_status_only(self) -> None:
        secret = b"solr_pass=XYZ123"
        encrypted = await age_tool.encrypt("age1stubpub", secret, secrets=self.secrets)
        await age_tool.keygen(".age/identity.txt", secrets=self.secrets)
        result = await age_tool.decrypt(
            ".age/identity.txt", encrypted.output.encode(), ".age/out.txt", secrets=self.secrets
        )
        self.assertTrue(result.ok)
        self.assertNotIn("solr_pass", result.output)
        self.assertIn(".age/out.txt", result.output)
        out = self.root / ".age" / "out.txt"
        self.assertEqual(out.read_bytes(), secret)
        self.assertEqual(out.stat().st_mode & 0o777, 0o600)

    async def test_output_is_redacted(self) -> None:
        result = await age_tool.run_argv(
            (str(self.bin_dir / "age"), "-r", "age1stubpub"),
            stdin=f"ECHO:cheie: {FAKE_IDENTITY}".encode(),
            secrets=self.secrets,
        )
        self.assertNotIn("AGE-SECRET-KEY-", result.output)
        self.assertIn(REDACTED, result.output)

    async def test_run_argv_applies_restrictive_umask_at_creation(self) -> None:
        target = self.root / "plaintext.txt"
        script = (
            "import os, sys; "
            "fd = os.open(sys.argv[1], os.O_CREAT | os.O_WRONLY, 0o666); "
            "os.write(fd, b'x'); os.close(fd)"
        )
        result = await age_tool.run_argv((sys.executable, "-c", script, str(target)))
        self.assertTrue(result.ok)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_paths_are_confined_to_project_root(self) -> None:
        for raw in ("../secret.txt", "/etc/passwd", ".age/../../x"):
            with self.assertRaises(age_tool.AgeError, msg=raw):
                age_tool.safe_path(raw)

    def test_recipient_is_validated(self) -> None:
        self.assertEqual(age_tool.validate_recipient("age1pq1example"), "age1pq1example")
        for raw in ("", "-r; rm -rf /", "ssh-ed25519 AAAA", "AGE1UPPER"):
            with self.assertRaises(age_tool.AgeError, msg=raw):
                age_tool.validate_recipient(raw)


class AgeIntegrationGuardsTests(unittest.TestCase):
    """Anti-drift: installer, .gitignore și instrucțiunile agenților CLI."""

    def test_gitignore_ignores_age_dir(self) -> None:
        self.assertIn(".age/", (ROOT_DIR / ".gitignore").read_text(encoding="utf-8"))

    def test_installer_auto_installs_age_with_pinned_sha256(self) -> None:
        installer = (ROOT_DIR / "install.sh").read_text(encoding="utf-8")
        fn = installer.split("ensure_age() {", 1)[1].split("\n}\nensure_age", 1)[0]
        self.assertIn('AGE_VERSION="1.4.0"', installer)
        self.assertIn('https://dl.filippo.io/age/v${AGE_VERSION}?for=${os}/${arch}', fn)
        self.assertIn("sha256sum -c", fn)
        self.assertIn("2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436", fn)
        self.assertIn("63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd", fn)
        self.assertIn('if [ "$NON_INTERACTIVE" -eq 1 ]; then', fn)
        self.assertIn("install -m 755", fn)
        self.assertIn("redact_stream", fn)
        self.assertNotIn("sudo apt", fn)
        subprocess.run(["bash", "-n", str(ROOT_DIR / "install.sh")], check=True)

    def test_task_instructions_expose_age_tool_safely(self) -> None:
        self.assertIn("tools/age.py", TASK_INSTRUCTIONS)
        self.assertIn("nu afișa chei private, identități, plaintext decriptat", TASK_INSTRUCTIONS)


if __name__ == "__main__":
    unittest.main()
