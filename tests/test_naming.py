"""Gardă de nume: produsul se numește Discord Bridge, nu Discord Local Dispecer."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CHECKED_FILES = (
    "README.md",
    "install.sh",
    "discord-agent.py",
    "security/allowlist.py",
    "security/redaction.py",
    "security/resource_guards.py",
)


class NamingTests(unittest.TestCase):
    def test_display_name_and_logger_namespace_use_discord_bridge(self) -> None:
        for relative in CHECKED_FILES:
            content = (ROOT_DIR / relative).read_text(encoding="utf-8")
            self.assertNotIn("Discord Local Dispecer", content, relative)
            self.assertNotIn("discord_local_dispecer", content, relative)
        self.assertIn("Discord Bridge", (ROOT_DIR / "README.md").read_text(encoding="utf-8"))
        self.assertIn('logger = logging.getLogger("discord_bridge")',
                      (ROOT_DIR / "discord-agent.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
