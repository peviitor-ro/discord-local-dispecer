"""Tool `age` (#117): transmitere securizată de mesaje/credentiale pentru agenții CLI.

Scriptul poate fi chemat direct de OpenCode/Kilo/agy:
    python tools/age.py keygen [--out .age/identity.txt]   # afișează DOAR cheia publică
    python tools/age.py pubkey --identity .age/identity.txt
    echo "text" | python tools/age.py encrypt --recipient age1...
    cat mesaj.age | python tools/age.py decrypt --identity .age/identity.txt --out .age/secret.txt

Reguli (#117): fără shell, fără dependențe Python, cheile/plaintextul nu apar
în argv, loguri sau răspuns Discord; toate căile rămân sub rădăcina proiectului.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import shutil
import signal
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from security.redaction import SecretRegistry, friendly_error_message

AGE_TIMEOUT_SECONDS = 60.0
DEFAULT_IDENTITY = ".age/identity.txt"
DEFAULT_DECRYPTED = ".age/decrypted.txt"
_RECIPIENT_RE = re.compile(r"^age1[0-9a-z]+$")
logger = logging.getLogger("discord_bridge.tools.age")


class AgeError(ValueError):
    """Eroare de validare a argumentelor/căilor."""


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    output: str


def find_binary(name: str) -> str | None:
    """Rezolvă binarul și în $HOME/.local/bin (PATH-ul systemd nu îl include)."""
    for candidate in (Path.home() / ".local" / "bin" / name, name):
        if shutil.which(str(candidate)):
            return str(candidate)
    return None


def safe_path(raw: str, *, root: Path | None = None) -> Path:
    """Validează că fișierul rămâne sub rădăcina proiectului."""
    base = Path(root if root is not None else ROOT_DIR).resolve()
    path = Path(raw)
    resolved = (path if path.is_absolute() else base / path).resolve()
    if not resolved.is_relative_to(base):
        raise AgeError("Calea trebuie să rămână în directorul proiectului.")
    if resolved.is_dir():
        raise AgeError("Calea trebuie să fie un fișier.")
    return resolved


def validate_recipient(recipient: str) -> str:
    value = recipient.strip()
    if not _RECIPIENT_RE.fullmatch(value):
        raise AgeError("recipient trebuie să fie o cheie publică age1...")
    return value


def _prepare_file(path: Path) -> None:
    created = not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if created:
        os.chmod(path.parent, 0o700)


def _secrets(reg: SecretRegistry | None) -> SecretRegistry:
    return reg if reg is not None else SecretRegistry()


async def _terminate_proc(proc) -> None:
    """Uccide grupul de procese și aștecă terminația (reutilizat de CancelledError/Timeout/OSError)."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await proc.wait()
    except ProcessLookupError:
        pass


async def run_argv(
    argv: tuple[str, ...],
    *,
    stdin: bytes = b"",
    secrets: SecretRegistry | None = None,
    timeout: float = AGE_TIMEOUT_SECONDS,
) -> ToolResult:
    """Execută age/age-keygen fără shell, cu timeout și ieșire redactată."""
    reg = _secrets(secrets)
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=ROOT_DIR,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            umask=0o077,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(stdin), timeout=timeout)
    except asyncio.CancelledError:
        # #246: la anulare externa (CancelledError e BaseException in 3.11+),
        # ramura de cleanup nu se execută; uccide procesul copil înainte de a relua anularea.
        if proc is not None:
            await _terminate_proc(proc)
        raise
    except (OSError, asyncio.TimeoutError):
        if proc is not None:
            await _terminate_proc(proc)
        logger.error("Tool %s eșuat: %s", argv[0], friendly_error_message())
        return ToolResult(False, friendly_error_message())
    raw = stdout.decode("utf-8", "replace").strip()
    output = reg.redact(raw)
    if proc.returncode != 0:
        err = stderr.decode("utf-8", "replace").strip()
        logger.error("Tool %s exit %s: %s", argv[0], proc.returncode, reg.redact(err or output))
        return ToolResult(False, friendly_error_message())
    return ToolResult(True, output)


def _binary_args(name: str) -> tuple[str, ...]:
    binary = find_binary(name)
    if not binary:
        raise AgeError(f"{name} nu este instalat; rulează install.sh.")
    return (binary,)


def keygen_args(out: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if out.exists():
        raise AgeError("Fișierul de identitate există deja; nu îl suprascriem.")
    return (
        (*_binary_args("age-keygen"), "-o", str(out)),
        (*_binary_args("age-keygen"), "-y", str(out)),
    )


def pubkey_args(identity: Path) -> tuple[str, ...]:
    if not identity.is_file():
        raise AgeError("Fișierul de identitate nu există.")
    return (*_binary_args("age-keygen"), "-y", str(identity))


def encrypt_args(recipient: str, *, armor: bool = True) -> tuple[str, ...]:
    args = [*_binary_args("age")]
    if armor:
        args.append("-a")
    args.extend(("-r", validate_recipient(recipient)))
    return tuple(args)


def decrypt_args(identity: Path, out: Path) -> tuple[str, ...]:
    if not identity.is_file():
        raise AgeError("Fișierul de identitate nu există.")
    return (*_binary_args("age"), "-d", "-i", str(identity), "-o", str(out))


async def keygen(
    raw_out: str = DEFAULT_IDENTITY, *, secrets: SecretRegistry | None = None
) -> ToolResult:
    """Generează o identitate (0600) și afișează DOAR cheia publică."""
    out = safe_path(raw_out)
    gen_argv, pub_argv = keygen_args(out)
    _prepare_file(out)
    result = await run_argv(gen_argv, secrets=secrets)
    if not result.ok:
        out.unlink(missing_ok=True)
        return result
    os.chmod(out, 0o600)
    pub = await run_argv(pub_argv, secrets=secrets)
    if not pub.ok:
        return pub
    first = pub.output.splitlines()[0] if pub.output else ""
    return ToolResult(True, first or "✅ Identitate generată (fără cheie publică).")


async def pubkey(
    raw_identity: str = DEFAULT_IDENTITY, *, secrets: SecretRegistry | None = None
) -> ToolResult:
    return await run_argv(pubkey_args(safe_path(raw_identity)), secrets=secrets)


async def encrypt(
    recipient: str,
    plaintext: bytes,
    *,
    armor: bool = True,
    secrets: SecretRegistry | None = None,
) -> ToolResult:
    """Criptează textul de pe stdin; output ASCII armor pentru Discord."""
    return await run_argv(
        encrypt_args(recipient, armor=armor),
        stdin=plaintext,
        secrets=secrets,
    )


async def decrypt(
    raw_identity: str,
    ciphertext: bytes,
    raw_out: str = DEFAULT_DECRYPTED,
    *,
    secrets: SecretRegistry | None = None,
) -> ToolResult:
    """Decriptează într-un fișier (0600); plaintextul nu ajunge la stdout."""
    identity = safe_path(raw_identity)
    out = safe_path(raw_out)
    if not identity.is_file():
        raise AgeError("Fișierul de identitate nu există.")
    tmp = out.with_name(f".{out.name}.tmp")
    _prepare_file(out)
    tmp.unlink(missing_ok=True)
    result = await run_argv(
        decrypt_args(identity, tmp), stdin=ciphertext, secrets=secrets
    )
    if not result.ok:
        tmp.unlink(missing_ok=True)
        return result
    os.chmod(tmp, 0o600)
    os.replace(tmp, out)
    os.chmod(out, 0o600)
    rel = out.relative_to(ROOT_DIR).as_posix()
    return ToolResult(True, f"✅ Decriptat în {rel} (conținutul nu e afișat).")


def _local_secrets() -> SecretRegistry:
    return SecretRegistry.from_env(
        ROOT_DIR / ".env",
        ROOT_DIR / "providers" / "groq.env",
        ROOT_DIR / "providers" / "openrouter.env",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tool age pentru mesaje securizate (#117).")
    sub = parser.add_subparsers(dest="action", required=True)

    p_keygen = sub.add_parser("keygen")
    p_keygen.add_argument("--out", default=DEFAULT_IDENTITY)

    p_pubkey = sub.add_parser("pubkey")
    p_pubkey.add_argument("--identity", default=DEFAULT_IDENTITY)

    p_enc = sub.add_parser("encrypt")
    p_enc.add_argument("--recipient", required=True)
    p_enc.add_argument("--armor", dest="armor", action="store_true", default=True)
    p_enc.add_argument("--no-armor", dest="armor", action="store_false")

    p_dec = sub.add_parser("decrypt")
    p_dec.add_argument("--identity", default=DEFAULT_IDENTITY)
    p_dec.add_argument("--out", default=DEFAULT_DECRYPTED)

    args = parser.parse_args(argv)
    secrets = _local_secrets()
    if args.action in ("encrypt", "decrypt"):
        data = sys.stdin.buffer.read()

    try:
        if args.action == "keygen":
            result = asyncio.run(keygen(args.out, secrets=secrets))
        elif args.action == "pubkey":
            result = asyncio.run(pubkey(args.identity, secrets=secrets))
        elif args.action == "encrypt":
            result = asyncio.run(
                encrypt(args.recipient, data, armor=args.armor, secrets=secrets)
            )
        else:
            result = asyncio.run(decrypt(args.identity, data, args.out, secrets=secrets))
    except AgeError as exc:
        print(f"⚠️ {secrets.redact(str(exc))}")
        return 2

    print(result.output)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
