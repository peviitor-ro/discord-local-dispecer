"""Teste pentru validatorul de configurare și gărzi de resurse (#3)."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from providers.groq import DEFAULT_MODEL

ROOT_DIR = Path(__file__).resolve().parent.parent
CHECK_CONFIG = ROOT_DIR / "tests" / "check_config.py"
INSTALL_SH = ROOT_DIR / "install.sh"
MAIN_EXAMPLE = ROOT_DIR / ".env.example"
GROQ_EXAMPLE = ROOT_DIR / "providers" / "groq.env.example"


def _load_check_config():
    spec = importlib.util.spec_from_file_location("check_config_under_test", CHECK_CONFIG)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CheckConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = _load_check_config()

    def _write_valid(self, tmp: Path, *, cooldown: str = "2", max_chars: str = "8000", timeout: str = "25") -> tuple[Path, Path, Path]:
        main_env = tmp / ".env"
        groq_env = tmp / "providers" / "groq.env"
        role = tmp / "rol_agent.info"
        groq_env.parent.mkdir(parents=True, exist_ok=True)
        main_env.write_text(
            f"DISCORD_TOKEN=dummy\nDISCORD_CHANNEL_ID=123\nDISCORD_USER_ID=456\nCOOLDOWN_SECONDS={cooldown}\n",
            encoding="utf-8",
        )
        groq_env.write_text(
            f"GROQ_API_KEY=gsk_FAKEKEY123456789012345678901234567890\n"
            f"MAX_INPUT_CHARS={max_chars}\nTIMEOUT_SECONDS={timeout}\n",
            encoding="utf-8",
        )
        role.write_text("rol\n", encoding="utf-8")
        return main_env, groq_env, role

    def test_valid_config_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp))
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])

    def test_missing_resource_limits_use_safe_defaults_with_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp), cooldown="", max_chars="", timeout="")
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertEqual(len(warnings), 3)
            joined = "\n".join(warnings)
            self.assertIn("COOLDOWN_SECONDS", joined)
            self.assertIn("MAX_INPUT_CHARS", joined)
            self.assertIn("TIMEOUT_SECONDS", joined)
            self.assertIn("`2`", joined)
            self.assertIn("`8000`", joined)
            self.assertIn("`25`", joined)

    def test_invalid_resource_limits_are_rejected_without_echoing_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp), cooldown="abc", max_chars="-5", timeout="nan")
            ok, errors, _ = self.module.run_config_checks(*paths)
            self.assertFalse(ok)
            self.assertEqual(len(errors), 3)
            for err in errors:
                self.assertNotIn("abc", err)
                self.assertNotIn("-5", err)
                self.assertNotIn("nan", err)

    def test_large_max_input_chars_warns_about_free_model_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._write_valid(Path(tmp), max_chars="24000")
            ok, errors, warnings = self.module.run_config_checks(*paths)
            self.assertTrue(ok)
            self.assertEqual(errors, [])
            self.assertTrue(any("MAX_INPUT_CHARS" in w and "8000" in w for w in warnings))

    def test_example_files_and_installer_are_in_sync(self) -> None:
        main_example = MAIN_EXAMPLE.read_text(encoding="utf-8")
        groq_example = GROQ_EXAMPLE.read_text(encoding="utf-8")
        installer = INSTALL_SH.read_text(encoding="utf-8")

        self.assertIn("COOLDOWN_SECONDS=2", main_example)
        self.assertIn("MAX_INPUT_CHARS=8000", groq_example)
        self.assertIn("TIMEOUT_SECONDS=25", groq_example)
        self.assertIn("DISCORD_TOKEN=\"\"", main_example)
        self.assertIn("GROQ_API_KEY=\"\"", groq_example)
        self.assertIn(f"GROQ_MODEL=\"{DEFAULT_MODEL}\"", groq_example)
        self.assertIn(f"GROQ_MODEL=\"{DEFAULT_MODEL}\"", installer)
        # Sursa de adevăr e în repo; installer-ul nu le suprascrie dacă există.
        self.assertIn('if [ ! -f "$PROJECT_DIR/.env.example" ]; then', installer)
        self.assertIn('if [ ! -f "$PROJECT_DIR/providers/groq.env.example" ]; then', installer)
        self.assertIn("MAX_INPUT_CHARS=8000", installer)
        # Validatorul repo și cel generat de installer trebuie să coincidă.
        self.assertEqual(CHECK_CONFIG.read_text(encoding="utf-8").strip(),
                         self._extract_installer_check_config(installer).strip())

    @staticmethod
    def _extract_installer_check_config(installer: str) -> str:
        start = 'cat << \'INNER\' > "$PROJECT_DIR/tests/check_config.py"\n'
        end = "\nINNER\nfi"
        return installer.split(start, 1)[1].split(end, 1)[0]


if __name__ == "__main__":
    unittest.main()
