"""Tool-uri GitHub pentru agenții CLI (#107): gh/git prin argv, fără shell.

Scriptul poate fi chemat direct de OpenCode/Kilo/agy:
    python tools/github.py issue-create --title "..." --body "..."
    python tools/github.py issue-comment --number 12 --body "..."
    python tools/github.py commit-push --message "..." --path fisier.py [--cwd subfolder]
    python tools/github.py pr-create --title "..." --body "..." [--cwd subfolder]
    python tools/github.py repo-clone --repo owner/name --dest subfolder
    python tools/github.py repo-create --name nume [--private]
Ieșirea e redactată înainte de a ajunge în loguri / răspuns Discord.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import signal
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from security.redaction import SecretRegistry, friendly_error_message
GH_TIMEOUT_SECONDS = 60.0
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
# #234: nume simplu de ramură/remote — nu refspec-uri (`:`), force-push (`+`) sau URL-uri.
REF_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/-]{0,99}$")
logger = logging.getLogger("discord_bridge.tools.github")


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    output: str


def _require_text(value: str, label: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{label} nu poate fi gol.")
    return text


def _validate_ref_name(value: str, label: str) -> str:
    clean = _require_text(value, label)
    if (
        not REF_NAME_RE.fullmatch(clean)
        or ".." in clean
        or "//" in clean
        or clean.endswith(("/", ".", ".lock"))
    ):
        raise ValueError(f"{label} invalid.")
    return clean


def resolve_cwd(cwd: str | None, *, root: Path = ROOT_DIR) -> Path:
    """Rezolvă `--cwd` doar într-un subfolder existent al rădăcinii proiectului (#126)."""
    base = Path(root).resolve()
    if cwd is None:
        return base
    raw = _require_text(cwd, "cwd")
    path = Path(raw)
    if path.is_absolute():
        raise ValueError("cwd trebuie să fie relativ la rădăcina proiectului.")
    resolved = (base / path).resolve()
    if not resolved.is_relative_to(base) or resolved == base or not resolved.is_dir():
        raise ValueError("cwd trebuie să fie un subfolder existent al proiectului.")
    return resolved


def _repo_args(repo: str | None) -> tuple[str, ...]:
    if not repo:
        return ()
    clean = repo.strip()
    if not REPO_RE.fullmatch(clean) or ".." in clean or clean.startswith("-"):
        raise ValueError("repo trebuie să fie de forma owner/name.")
    return ("--repo", clean)


def issue_create_args(
    title: str,
    body: str,
    repo: str | None = None,
    *,
    labels: tuple[str, ...] = (),
) -> tuple[str, ...]:
    args = [
        "gh", "issue", "create",
        "--title", _require_text(title, "title"),
        "--body", _require_text(body, "body"),
    ]
    for label in labels:
        clean = str(label).strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,50}", clean):
            raise ValueError("label invalid.")
        args.extend(("--label", clean))
    return tuple(args) + _repo_args(repo)


def issue_comment_args(number: int | str, body: str, repo: str | None = None) -> tuple[str, ...]:
    raw = str(number).strip()
    if not raw.isascii() or not raw.isdigit() or int(raw) <= 0:
        raise ValueError("number trebuie să fie un număr pozitiv.")
    return ("gh", "issue", "comment", raw, "--body", _require_text(body, "body")) + _repo_args(repo)


def pr_create_args(
    title: str,
    body: str,
    *,
    base: str | None = None,
    head: str | None = None,
    repo: str | None = None,
) -> tuple[str, ...]:
    args = [
        "gh", "pr", "create",
        "--title", _require_text(title, "title"),
        "--body", _require_text(body, "body"),
    ]
    for flag, value in (("--base", base), ("--head", head)):
        if value:
            clean = _require_text(value, flag.lstrip("-"))
            if any(ch.isspace() for ch in clean):
                raise ValueError(f"{flag.lstrip('-')} conține spații.")
            args.extend((flag, clean))
    return tuple(args) + _repo_args(repo)


def repo_clone_args(repo: str, dest: str, *, root: Path = ROOT_DIR) -> tuple[str, ...]:
    """Construiește `git clone` într-un subfolder relativ la rădăcina proiectului."""
    clean_repo = _require_text(repo, "repo")
    if not REPO_RE.fullmatch(clean_repo) or ".." in clean_repo or clean_repo.startswith("-"):
        raise ValueError("repo trebuie să fie de forma owner/name.")
    raw_dest = _require_text(dest, "dest")
    path = Path(raw_dest)
    base = Path(root).resolve()
    if path.is_absolute():
        raise ValueError("dest trebuie să fie relativ la rădăcina proiectului.")
    resolved = (base / path).resolve()
    if not resolved.is_relative_to(base) or resolved == base:
        raise ValueError("dest în afara rădăcinii proiectului.")
    return ("git", "clone", f"https://github.com/{clean_repo}.git", path.as_posix())


def repo_create_args(name: str, *, private: bool = False) -> tuple[str, ...]:
    """Construiește `gh repo create` cu nume validat (fără shell)."""
    clean = _require_text(name, "name")
    if not NAME_RE.fullmatch(clean) or clean.startswith(("-", ".")):
        raise ValueError("name invalid pentru repo GitHub.")
    return ("gh", "repo", "create", clean) + (("--private",) if private else ())


def commit_push_commands(
    message: str,
    paths: list[str] | tuple[str, ...],
    *,
    remote: str = "origin",
    branch: str | None = None,
    root: Path = ROOT_DIR,
) -> tuple[tuple[str, ...], ...]:
    """Construiește secvența git add → commit → push, limitată la `${root}`."""
    text = _require_text(message, "message")
    if not paths:
        raise ValueError("Cel puțin un path e obligatoriu.")
    safe_paths: list[str] = []
    base = Path(root).resolve()
    for raw in paths:
        path = Path(raw)
        if path.is_absolute():
            raise ValueError("Path-urile trebuie să fie relative la rădăcina proiectului.")
        resolved = (base / path).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError("Path în afara rădăcinii proiectului.")
        safe_paths.append(path.as_posix())
    safe_remote = _validate_ref_name(remote, "remote")
    push = ("git", "push", safe_remote)
    if branch is not None:
        push += (_validate_ref_name(branch, "branch"),)
    return (
        ("git", "add", "--", *safe_paths),
        ("git", "commit", "-m", text, "--", *safe_paths),
        push,
    )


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
    argv: tuple[str, ...] | list[str],
    *,
    cwd: Path = ROOT_DIR,
    timeout: float = GH_TIMEOUT_SECONDS,
    secrets: SecretRegistry | None = None,
) -> ToolResult:
    """Execută o singură comandă fără shell, cu timeout, kill și redactare (#130)."""
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.CancelledError:
        # #246: la anulare externa (CancelledError e BaseException in 3.11+),
        # ramura de cleanup nu se execută; uccide procesul copil înainte de a relua anularea.
        if proc is not None:
            await _terminate_proc(proc)
        raise
    except (OSError, asyncio.TimeoutError) as exc:
        if proc is not None:
            await _terminate_proc(proc)
        logger.error("Tool %s eșuat: %s", argv[0], friendly_error_message())
        del exc
        return ToolResult(False, friendly_error_message())
    raw = (stdout + stderr).decode("utf-8", "replace").strip()
    output = secrets.redact(raw) if secrets is not None else raw
    return ToolResult(proc.returncode == 0, output or "OK")


async def run_actions(
    actions: tuple[tuple[str, ...], ...],
    *,
    cwd: Path = ROOT_DIR,
    timeout: float = GH_TIMEOUT_SECONDS,
    secrets: SecretRegistry | None = None,
) -> ToolResult:
    """Rulează secvențial acțiunile; se oprește la prima eșuare."""
    outputs: list[str] = []
    for argv in actions:
        result = await run_argv(argv, cwd=cwd, timeout=timeout, secrets=secrets)
        outputs.append(result.output)
        if not result.ok:
            return ToolResult(False, "\n".join(outputs))
    return ToolResult(True, "\n".join(outputs))


def _local_secrets() -> SecretRegistry:
    return SecretRegistry.from_env(
        ROOT_DIR / ".env",
        ROOT_DIR / "providers" / "groq.env",
        ROOT_DIR / "providers" / "openrouter.env",
    )


def main(argv: list[str] | None = None, *, root: Path = ROOT_DIR) -> int:
    parser = argparse.ArgumentParser(description="Tool-uri GitHub pentru agenții CLI.")
    sub = parser.add_subparsers(dest="action", required=True)

    p_issue = sub.add_parser("issue-create")
    p_issue.add_argument("--title", required=True)
    p_issue.add_argument("--body", required=True)
    p_issue.add_argument("--repo")

    p_comment = sub.add_parser("issue-comment")
    p_comment.add_argument("--number", required=True)
    p_comment.add_argument("--body", required=True)
    p_comment.add_argument("--repo")

    p_pr = sub.add_parser("pr-create")
    p_pr.add_argument("--title", required=True)
    p_pr.add_argument("--body", required=True)
    p_pr.add_argument("--base")
    p_pr.add_argument("--head")
    p_pr.add_argument("--repo")

    p_commit = sub.add_parser("commit-push")
    p_commit.add_argument("--message", required=True)
    p_commit.add_argument("--path", action="append", required=True)
    p_commit.add_argument("--remote", default="origin")
    p_commit.add_argument("--branch")

    p_clone = sub.add_parser("repo-clone")
    p_clone.add_argument("--repo", required=True)
    p_clone.add_argument("--dest", required=True)

    p_create = sub.add_parser("repo-create")
    p_create.add_argument("--name", required=True)
    p_create.add_argument("--private", action="store_true")

    for parser_action in (p_issue, p_comment, p_pr, p_commit):
        parser_action.add_argument("--cwd", help="subfolder al proiectului (ex. repo clonat)")

    args = parser.parse_args(argv)
    secrets = _local_secrets()
    try:
        cwd = resolve_cwd(getattr(args, "cwd", None), root=root)
        if args.action == "issue-create":
            actions = (issue_create_args(args.title, args.body, args.repo),)
        elif args.action == "issue-comment":
            actions = (issue_comment_args(args.number, args.body, args.repo),)
        elif args.action == "pr-create":
            actions = (pr_create_args(args.title, args.body, base=args.base, head=args.head, repo=args.repo),)
        elif args.action == "repo-clone":
            actions = (repo_clone_args(args.repo, args.dest, root=root),)
        elif args.action == "repo-create":
            actions = (repo_create_args(args.name, private=args.private),)
        else:
            actions = commit_push_commands(
                args.message, args.path, remote=args.remote, branch=args.branch, root=cwd
            )
    except ValueError as exc:
        print(f"⚠️ {secrets.redact(str(exc))}")
        return 2

    result = asyncio.run(run_actions(actions, cwd=cwd, secrets=secrets))
    print(result.output)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
