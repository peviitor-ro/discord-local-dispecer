"""Regresie pentru #246: run_argv nu lăsa procese copil orfane la CancelledError.

Verifică că, atunci când un task run_argv este anulat în timp ce rulează un
subproces lung, procesul copil este ucis (killpg + wait) înainte de a relua
anularea. Fără rețea, fără binare externe (folosește python de sistem + sleep).
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

import tools.age as age_tool
import tools.github as github_tool


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class RunArgvCancelTests(unittest.IsolatedAsyncioTestCase):
    """Verifică curățarea procesului copil la CancelledError pentru ambele run_argv."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _pid_script(self, pid_file: Path) -> str:
        """Script care scrie PID-ul propriu apoi dorme 30 de secunde."""
        return (
            "import os, time; "
            f"open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
            "time.sleep(30)"
        )

    async def _wait_for_pid_file(self, pid_file: Path) -> int:
        for _ in range(1000):
            if pid_file.exists():
                return int(pid_file.read_text().strip())
            await asyncio.sleep(0.01)
        raise AssertionError(f"PID file nu a fost creat: {pid_file}")

    async def _run_and_cancel(self, run_argv, pid_file: Path) -> None:
        pid_file.unlink(missing_ok=True)
        task = asyncio.create_task(
            run_argv((sys.executable, "-c", self._pid_script(pid_file), str(pid_file)))
        )
        pid = await self._wait_for_pid_file(pid_file)
        self.assertTrue(_process_alive(pid), "subprocesul ar trebui să ruleze înainte de cancel")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(
            _process_alive(pid),
            f"subprocesul {pid} ar trebui să fie ucis după cancel (orfan)",
        )

    async def test_github_run_argv_cancel_kills_subprocess(self) -> None:
        pid_file = self.root / "github_cancel_pid.txt"
        await self._run_and_cancel(github_tool.run_argv, pid_file)

    async def test_age_run_argv_cancel_kills_subprocess(self) -> None:
        pid_file = self.root / "age_cancel_pid.txt"
        await self._run_and_cancel(age_tool.run_argv, pid_file)


if __name__ == "__main__":
    unittest.main()
