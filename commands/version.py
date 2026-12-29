"""Comandă `!version` (#202): versiune build, commit git și identitatea instanței.

Nu apelează niciun LLM și nu face cereri de rețea, deci răspunde instant chiar și
când providerii sunt indisponibili sau rate-limited. Utilă când rulezi mai multe
instanțe (foldere / servicii sau mai multe Raspberry Pi): fiecare instanță permisă
răspunde cu propriul commit, folder/serviciu și host.

Versiunea vine direct din `pyproject.toml` (sursa unică de adevăr), nu dintr-o
constantă duplicată care ar putea rămâne în urmă la un release.
"""

from __future__ import annotations

import platform
import socket
import subprocess
import tomllib
from pathlib import Path

from commands.registry import Command, CommandRegistry
from providers.fallback import PROVIDER_ORDER
from security.resource_guards import Cooldown

ROOT_DIR = Path(__file__).resolve().parent.parent
FALLBACK_LABEL = {"openrouter": "OpenRouter", "groq": "Groq"}


def _package_version(root_dir: Path) -> str:
    try:
        data = tomllib.loads((root_dir / "pyproject.toml").read_text(encoding="utf-8"))
        version = data.get("project", {}).get("version")
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return "necunoscută"
    return str(version) if version else "necunoscută"


def _git_describe(root_dir: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "describe", "--tags", "--always"],
            cwd=root_dir,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "indisponibil"
    if proc.returncode != 0 or not proc.stdout.strip():
        return "indisponibil"
    # Doar prima linie și limitată ca lungime; stderr nu ajunge niciodată în răspuns.
    return proc.stdout.strip().splitlines()[0][:80]


def build_version_text(*, root_dir: Path = ROOT_DIR) -> str:
    version = _package_version(root_dir)
    version_label = version if version.startswith("v") or version == "necunoscută" else f"v{version}"
    commit = _git_describe(root_dir)
    folder = root_dir.name or "bridge"
    fallback_order = " → ".join(FALLBACK_LABEL.get(name, name) for name in PROVIDER_ORDER)
    return "\n".join(
        [
            f"🏷️ Bridge: {version_label} · Commit: {commit}",
            f"📁 Folder: {folder} · Serviciu: {folder}.service",
            f"🖥️ Host: {socket.gethostname()} · Python: {platform.python_version()}",
            f"🔁 Fallback LLM: {fallback_order}",
        ]
    )


def register(
    registry: CommandRegistry,
    *,
    cooldown: Cooldown | None = None,
    root_dir: Path = ROOT_DIR,
) -> None:
    async def handler(content: str) -> str:
        # Ca la !help (#138): nu trece prin dispatch_message (nu consumă LLM),
        # dar respectă aceeași gardă de cooldown.
        if cooldown is not None and not cooldown.allow():
            return ""
        return build_version_text(root_dir=root_dir)

    registry.register(
        Command(
            name="version",
            handler=handler,
            description="arată versiunea, commit-ul, instanța și hostul",
        )
    )
