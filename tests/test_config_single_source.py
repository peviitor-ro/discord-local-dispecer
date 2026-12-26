"""Teste anti-drift pentru sursa unică de configurare (#34). Fără rețea/secrete reale."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from providers.groq import DEFAULT_MAX_OUTPUT_TOKENS, DEFAULT_MODEL, GroqConfig
from security.config import (
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_MAX_OUTPUT_TOKENS as CONFIG_MAX_OUTPUT_TOKENS,
    DEFAULT_TIMEOUT_SECONDS,
    MIN_COOLDOWN_SECONDS,
    MIN_MAX_INPUT_CHARS,
    MIN_MAX_OUTPUT_TOKENS,
    MIN_TIMEOUT_SECONDS,
    parse_numeric,
)
from security.resource_guards import (
    DEFAULT_COOLDOWN_SECONDS as GUARDS_COOLDOWN,
    DEFAULT_MAX_INPUT_CHARS as GUARDS_MAX_INPUT,
    DEFAULT_TIMEOUT_SECONDS as GUARDS_TIMEOUT,
    ResourceLimits,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
CHECK_CONFIG = ROOT_DIR / "tests" / "check_config.py"
INSTALL_SH = ROOT_DIR / "install.sh"


def _load_check_config():
    spec = importlib.util.spec_from_file_location("check_config_single_source", CHECK_CONFIG)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_envs(
    tmp: Path, *, cooldown: str, max_input: str, timeout: str
) -> tuple[Path, Path, Path]:
    main_env = tmp / ".env"
    groq_env = tmp / "providers" / "groq.env"
    role = tmp / "rol_agent.info"
    groq_env.parent.mkdir(parents=True, exist_ok=True)
    main_env.write_text(
        "DISCORD_TOKEN=dummy\nDISCORD_CHANNEL_ID=123\nDISCORD_USER_ID=456\n"
        f"COOLDOWN_SECONDS={cooldown}\n",
        encoding="utf-8",
    )
    groq_env.write_text(
        "GROQ_API_KEY=gsk_FAKEKEY123456789012345678901234567890\n"
        f"MAX_INPUT_CHARS={max_input}\nTIMEOUT_SECONDS={timeout}\n",
        encoding="utf-8",
    )
    role.write_text("rol\n", encoding="utf-8")
    return main_env, groq_env, role


class ConfigSingleSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.check_config = _load_check_config()

    @staticmethod
    def _validator_ok(raw: str, *, minimum: float | int, integer: bool = False) -> bool:
        if not raw:
            return True  # lipsă → default sigur + avertisment, nu eroare
        parsed = parse_numeric(raw, integer=integer)
        return parsed is not None and parsed >= minimum

    def test_defaults_are_shared_by_all_consumers(self) -> None:
        self.assertEqual(GUARDS_COOLDOWN, DEFAULT_COOLDOWN_SECONDS)
        self.assertEqual(GUARDS_MAX_INPUT, DEFAULT_MAX_INPUT_CHARS)
        self.assertEqual(GUARDS_TIMEOUT, DEFAULT_TIMEOUT_SECONDS)
        self.assertEqual(CONFIG_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS)
        self.assertEqual(self.check_config.DEFAULT_COOLDOWN_SECONDS, DEFAULT_COOLDOWN_SECONDS)
        self.assertEqual(self.check_config.DEFAULT_MAX_INPUT_CHARS, DEFAULT_MAX_INPUT_CHARS)
        self.assertEqual(self.check_config.DEFAULT_TIMEOUT_SECONDS, DEFAULT_TIMEOUT_SECONDS)
        self.assertEqual(self.check_config.MIN_COOLDOWN_SECONDS, MIN_COOLDOWN_SECONDS)
        self.assertEqual(self.check_config.MIN_MAX_INPUT_CHARS, MIN_MAX_INPUT_CHARS)
        self.assertEqual(self.check_config.MIN_TIMEOUT_SECONDS, MIN_TIMEOUT_SECONDS)

    def test_runtime_and_validator_agree_on_accepted_values(self) -> None:
        cases = (
            ("0", "1", "0.1"),          # minime acceptate
            ("2.5", "4000", "0.5"),     # sub minimul validatorului vechi (timeout 0.5)
            ("", "", ""),               # lipsă → default + avertisment
            ("-0.1", "0", "0.09"),      # sub minime
            ("nan", "abc", "inf"),      # invalide
        )
        for cooldown, max_input, timeout in cases:
            with self.subTest(cooldown=cooldown, max_input=max_input, timeout=timeout):
                with tempfile.TemporaryDirectory() as tmp:
                    paths = _write_envs(Path(tmp), cooldown=cooldown, max_input=max_input, timeout=timeout)
                    ok, errors, _ = self.check_config.run_config_checks(*paths)
                    limits = ResourceLimits.from_env(paths[0], paths[1])
                    cfg = GroqConfig.from_env(paths[1])

                    valid = (
                        self._validator_ok(cooldown, minimum=MIN_COOLDOWN_SECONDS),
                        self._validator_ok(max_input, minimum=MIN_MAX_INPUT_CHARS, integer=True),
                        self._validator_ok(timeout, minimum=MIN_TIMEOUT_SECONDS),
                    )
                    self.assertEqual(ok, all(valid))
                    self.assertEqual(len(errors), 3 - sum(valid))
                    self.assertEqual(
                        limits.cooldown_seconds,
                        float(cooldown) if valid[0] and cooldown else float(DEFAULT_COOLDOWN_SECONDS),
                    )
                    self.assertEqual(
                        limits.max_input_chars,
                        int(max_input) if valid[1] and max_input else DEFAULT_MAX_INPUT_CHARS,
                    )
                    self.assertEqual(
                        limits.timeout_seconds,
                        float(timeout) if valid[2] and timeout else float(DEFAULT_TIMEOUT_SECONDS),
                    )
                    self.assertEqual(cfg.max_input_chars, limits.max_input_chars)
                    self.assertEqual(cfg.timeout_seconds, limits.timeout_seconds)

    def test_max_output_tokens_and_empty_model_fall_back_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            groq_env = Path(tmp) / "groq.env"
            groq_env.write_text("GROQ_MODEL=   \nMAX_OUTPUT_TOKENS=0\n", encoding="utf-8")
            cfg = GroqConfig.from_env(groq_env)
            self.assertEqual(cfg.model, DEFAULT_MODEL)
            self.assertEqual(cfg.max_output_tokens, DEFAULT_MAX_OUTPUT_TOKENS)

            groq_env.write_text("MAX_OUTPUT_TOKENS=1\n", encoding="utf-8")
            self.assertEqual(GroqConfig.from_env(groq_env).max_output_tokens, 1)
            self.assertEqual(MIN_MAX_OUTPUT_TOKENS, 1)

    def test_installer_declares_shared_config_file(self) -> None:
        self.assertIn("security/config.py", INSTALL_SH.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
