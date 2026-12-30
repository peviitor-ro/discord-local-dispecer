"""Comanda `!task` (#107, #108): rulează promptul de pe Discord prin agenți CLI.

Lanț de fallback la limită zilnică: OpenCode → Kilo → `agy` (#109/#111/#224).
Tool-urile GitHub sunt expuse în `tools/github.py` și apelate de agent prin
`python tools/github.py ...` (gh/git cu argv validat, fără shell).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import shutil
import signal
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from commands.dispatch import dispatch_message
from commands.registry import Command, CommandRegistry
from providers.base import ProviderResponse
from security.config import DEFAULT_TASK_PROVIDERS, parse_provider_list
from security.env import read_env_values
from security.redaction import SecretRegistry, friendly_error_message
from security.resource_guards import Cooldown, ResourceLimits, truncate_input

ROOT_DIR = Path(__file__).resolve().parent.parent
MAIN_ENV = ROOT_DIR / ".env"
TASK_TIMEOUT_SECONDS = 300.0
RATE_LIMIT_MARKERS = (
    "daily limit", "quota exceeded", "rate limit exceeded", "usage limit", "limit reached",
)

# #214: reținerea limitelor CLI între comenzi și reporniri (fișier gitignored, 0600).
LIMITS_STATE_FILE = ROOT_DIR / ".opencode-data" / "cli-limits.json"
CLI_LIMIT_NAMES = frozenset({"opencode", "kilo", "agy"})
DEFAULT_CLI_LIMIT_BACKOFF_SECONDS = 15 * 60.0
MAX_CLI_LIMIT_BACKOFF_SECONDS = 24 * 3600.0

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_DURATION_UNIT_SECONDS = {
    "ms": 0.001,
    "millisecond": 0.001,
    "milliseconds": 0.001,
    "s": 1.0,
    "sec": 1.0,
    "secs": 1.0,
    "second": 1.0,
    "seconds": 1.0,
    "m": 60.0,
    "min": 60.0,
    "mins": 60.0,
    "minute": 60.0,
    "minutes": 60.0,
    "h": 3600.0,
    "hour": 3600.0,
    "hours": 3600.0,
}
_RETRY_AFTER_RE = re.compile(
    r"retry[- _]?after[\"'\s:=]+(\d+(?:\.\d+)?)\s*([a-z]+)?\b",
    re.IGNORECASE,
)
_TRY_AGAIN_RE = re.compile(
    r"try again in\s+(\d+(?:\.\d+)?)\s*([a-z]+)\b",
    re.IGNORECASE,
)


def _clean_reason(text: str, secrets: SecretRegistry | None = None) -> str:
    raw = secrets.redact(text) if secrets is not None else text
    return " ".join(_CONTROL_CHARS_RE.sub(" ", str(raw)).split())[:200]


def _valid_backoff(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0 or seconds > MAX_CLI_LIMIT_BACKOFF_SECONDS:
        return None
    return seconds


def extract_retry_after_seconds(text: str) -> float | None:
    """Extrage doar durate explicite date de provider (retry-after / try again in), în secunde."""
    for pattern in (_RETRY_AFTER_RE, _TRY_AGAIN_RE):
        match = pattern.search(text or "")
        if not match:
            continue
        unit = (match.group(2) or "s").lower()
        factor = _DURATION_UNIT_SECONDS.get(unit)
        if factor is None:
            continue
        seconds = _valid_backoff(float(match.group(1)) * factor)
        if seconds is not None:
            return seconds
    return None


class CliLimitRegistry:
    """Registru persistent al limitelor CLI (#214).

    Cu `state_path=None` rulează doar în memorie (folosit implicit în teste/unități izolate).
    Cu `state_path` dat, scrie atomic JSON cu permisiuni 0600 și reîncarcă de pe disc când fișierul
    se schimbă extern. Nu aruncă excepții pe erori de disc și nu afectează cooldown-ul global al botului.
    """

    def __init__(
        self,
        state_path: Path | None = None,
        *,
        secrets: SecretRegistry | None = None,
        clock: Callable[[], float] = time.time,
        default_backoff_seconds: float = DEFAULT_CLI_LIMIT_BACKOFF_SECONDS,
    ) -> None:
        self._state_path = state_path
        self._secrets = secrets
        self._clock = clock
        self._default_backoff = max(1.0, float(default_backoff_seconds))
        self._entries: dict[str, dict[str, Any]] = {}
        self._mtime_ns: int | None = None
        self._load()

    def _load(self) -> None:
        entries: dict[str, dict[str, Any]] = {}
        mtime_ns: int | None = None
        if self._state_path is not None:
            try:
                st = self._state_path.stat()
                mtime_ns = st.st_mtime_ns
                if st.st_size <= 262_144:
                    raw = json.loads(self._state_path.read_text(encoding="utf-8"))
                else:
                    raw = None
                if isinstance(raw, dict):
                    for name, item in raw.items():
                        if name not in CLI_LIMIT_NAMES or not isinstance(item, dict):
                            continue
                        limited_at = item.get("limited_at")
                        if (
                            isinstance(limited_at, bool)
                            or not isinstance(limited_at, (int, float))
                            or not math.isfinite(float(limited_at))
                            or limited_at <= 0
                        ):
                            continue
                        retry_after = _valid_backoff(item.get("retry_after"))
                        reason = _clean_reason(str(item.get("reason") or ""), self._secrets)
                        entries[name] = {
                            "limited_at": float(limited_at),
                            "reason": reason or "rate-limit",
                            "retry_after": retry_after,
                        }
            except (OSError, ValueError):
                entries = {}
                mtime_ns = None
        self._entries = entries
        self._mtime_ns = mtime_ns

    def _maybe_reload(self) -> None:
        if self._state_path is None:
            return
        try:
            mtime_ns = self._state_path.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        if mtime_ns != self._mtime_ns:
            self._load()

    def _save(self) -> None:
        if self._state_path is None:
            return
        tmp_name: str | None = None
        try:
            parent = self._state_path.parent
            parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            payload = json.dumps(self._entries, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=parent, prefix=".cli-limits-", suffix=".tmp", delete=False
            ) as handle:
                tmp_name = handle.name
                handle.write(payload)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self._state_path)
            tmp_name = None
            self._mtime_ns = self._state_path.stat().st_mtime_ns
        except OSError as exc:
            logging.getLogger(__name__).warning("Nu am putut salva registrul de limite CLI: %s", exc.__class__.__name__)
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def _backoff_seconds(self, entry: dict[str, Any]) -> float:
        retry_after = _valid_backoff(entry.get("retry_after"))
        return retry_after if retry_after is not None else self._default_backoff

    def record_limit(
        self,
        provider: str,
        *,
        reason: str = "",
        retry_after: float | None = None,
    ) -> None:
        if provider not in CLI_LIMIT_NAMES:
            return
        self._maybe_reload()
        self._entries[provider] = {
            "limited_at": float(self._clock()),
            "reason": _clean_reason(reason, self._secrets) or "rate-limit",
            "retry_after": _valid_backoff(retry_after),
        }
        self._save()

    def record_success(self, provider: str) -> None:
        self._maybe_reload()
        if provider in self._entries:
            del self._entries[provider]
            self._save()

    def get(self, provider: str) -> dict[str, Any] | None:
        self._maybe_reload()
        entry = self._entries.get(provider)
        return dict(entry) if entry is not None else None

    def remaining_seconds(self, provider: str) -> float:
        entry = self.get(provider)
        if entry is None:
            return 0.0
        until = float(entry["limited_at"]) + self._backoff_seconds(entry)
        return max(0.0, until - float(self._clock()))

    def is_limited(self, provider: str) -> bool:
        return self.remaining_seconds(provider) > 0

TASK_INSTRUCTIONS = (
    "Ai la dispoziție tool-ul local `python tools/github.py` pentru acțiuni GitHub "
    "(doar când utilizatorul le cere explicit):\n"
    "  issue-create --title \"...\" --body \"...\" [--repo owner/name] [--cwd <subfolder>]\n"
    "  issue-comment --number <n> --body \"...\" [--repo owner/name] [--cwd <subfolder>]\n"
    "  commit-push --message \"...\" --path <fișier> [--path <fișier> ...] [--cwd <subfolder>]\n"
    "  pr-create --title \"...\" --body \"...\" [--base main] [--head <branch>] [--cwd <subfolder>]\n"
    "  repo-clone --repo owner/name --dest <subfolder>\n"
    "  repo-create --name <nume> [--private]\n"
    "După repo-clone, folosește --cwd <subfolder> pentru commit-push / pr-create în clonă.\n"
    "Ai la dispoziție și `python tools/age.py` pentru mesaje/credentiale securizate "
    "(doar la cerere explicită): keygen, pubkey, encrypt --recipient age1..., "
    "decrypt --identity <fișier> --out <fișier>; textul se citește de pe stdin, "
    "iar decriptarea se scrie în fișier, nu la stdout.\n"
    "Lucrează doar în directorul proiectului; nu afișa chei private, identități, "
    "plaintext decriptat, tokeni sau alte secrete."
)

TaskProvider = Callable[[str], Awaitable[ProviderResponse]]
TASK_CHAIN: tuple[str, ...] = DEFAULT_TASK_PROVIDERS


def load_task_chain(main_env: Path = MAIN_ENV) -> tuple[str, ...]:
    """Citește ordinea providerilor din .env (TASK_PROVIDERS), fără a loga valori."""
    return parse_provider_list(read_env_values(main_env).get("TASK_PROVIDERS"))


def find_cli(provider: str) -> str | None:
    """Găsește binarul în PATH sau în locațiile instalate local de #104."""
    home = Path.home()
    candidates = (
        provider,
        str(home / ".local" / "bin" / provider),
        str(home / f".{provider}" / "bin" / provider),
    )
    for candidate in candidates:
        if shutil.which(candidate) or (
            Path(candidate).is_file() and os.access(candidate, os.X_OK)
        ):
            return candidate
    return None


def find_opencode() -> str | None:
    return find_cli("opencode")


def find_kilo() -> str | None:
    return find_cli("kilo")


def build_task_prompt(
    user_prompt: str,
    role_text: str = "",
    max_input_chars: int = 8000,
    secrets: SecretRegistry | None = None,
) -> str:
    """Asamblează rolul (redactat, #129) + instrucțiunile + cererea (trunchiată)."""
    prompt, _ = truncate_input(user_prompt.strip(), max_input_chars)
    registry = secrets or SecretRegistry()
    safe_role = registry.redact(role_text.strip()) if role_text else ""
    parts = [part.strip() for part in (safe_role, TASK_INSTRUCTIONS) if part and part.strip()]
    parts.append(f"Cerere: {prompt}")
    return "\n\n".join(parts)


# #142: allowlist de variabile moștenite de subprocessele CLI (defense-in-depth).
TASK_ENV_ALLOWLIST = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "GH_CONFIG_DIR",
        "GIT_CONFIG_GLOBAL",
        "XDG_CONFIG_HOME",
    }
)


def task_env() -> dict[str, str]:
    """Mediu minim cu allowlist + CLI-urile locale + cache/data în proiect (#142)."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key in TASK_ENV_ALLOWLIST or key.startswith("LC_")
    }
    home = Path.home()
    extra_paths = (home / ".local" / "bin", home / ".opencode" / "bin", home / ".kilo" / "bin")
    env["PATH"] = ":".join(str(path) for path in extra_paths) + ":" + env.get("PATH", "")
    env["XDG_CACHE_HOME"] = str(ROOT_DIR / ".opencode-cache")
    env["XDG_DATA_HOME"] = str(ROOT_DIR / ".opencode-data")
    return env


async def kill_on_timeout(proc: asyncio.subprocess.Process | None) -> None:
    """Ucide procesul și grupul său la timeout, apoi îl așteaptă (#130, #173)."""
    if proc is None:
        return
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


_ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def _extract_opencode_text(stdout: bytes) -> str | None:
    parts: list[str] = []
    for line in stdout.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, json.JSONDecodeError):
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") != "text":
            continue
        part = obj.get("part")
        if not isinstance(part, dict):
            continue
        text = part.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text)
    if not parts:
        return None
    return "\n".join(parts).strip()


async def run_agent(
    prompt: str,
    *,
    provider: str,
    timeout: float = TASK_TIMEOUT_SECONDS,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    secrets: SecretRegistry | None = None,
) -> ProviderResponse:
    """Invocă `<provider> run --auto` fără shell, cu timeout și răspuns redactat."""
    finder = find_opencode if provider == "opencode" else find_kilo
    binary = finder()
    if not binary:
        return ProviderResponse(ok=False, error=f"{provider} nu este instalat")
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            binary, "run", "--format", "json", "--auto", prompt,
            cwd=cwd,
            env=env if env is not None else task_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        await kill_on_timeout(proc)
        return ProviderResponse(ok=False, error=friendly_error_message())
    except OSError:
        await kill_on_timeout(proc)
        return ProviderResponse(ok=False, error=friendly_error_message())

    stderr_text = stderr.decode("utf-8", "replace")
    stdout_text = stdout.decode("utf-8", "replace")
    extracted = _extract_opencode_text(stdout)
    if extracted is not None:
        raw = extracted
    else:
        raw = strip_ansi(stdout_text)
    combined = stdout_text + "\n" + stderr_text
    text = secrets.redact(raw) if secrets is not None else raw
    if proc.returncode != 0:
        check_text = secrets.redact(combined) if secrets is not None else combined
        if any(marker in check_text.lower() for marker in RATE_LIMIT_MARKERS) or any(marker in text.lower() for marker in RATE_LIMIT_MARKERS):
            snippet = _clean_reason(check_text, secrets)[:160]
            return ProviderResponse(
                ok=False,
                error=f"rate-limit: {snippet}" if snippet else "rate-limit",
                status_code=429,
                retry_after=extract_retry_after_seconds(check_text),
            )
        return ProviderResponse(ok=False, error=text[:200] or friendly_error_message())
    # Detect rate-limit even on exit 0 (some CLIs print limit then exit success).
    if any(marker in text.lower() for marker in RATE_LIMIT_MARKERS) or any(marker in combined.lower() for marker in RATE_LIMIT_MARKERS):
        snippet = _clean_reason(combined, secrets)[:160]
        return ProviderResponse(
            ok=False,
            error=f"rate-limit: {snippet}" if snippet else "rate-limit",
            status_code=429,
            retry_after=extract_retry_after_seconds(combined),
        )
    return ProviderResponse(
        ok=True,
        text=text or "✅ Task finalizat (fără output).",
        provider=provider,
    )


async def run_opencode(prompt: str, **kwargs) -> ProviderResponse:
    return await run_agent(prompt, provider="opencode", **kwargs)


async def run_kilo(prompt: str, **kwargs) -> ProviderResponse:
    return await run_agent(prompt, provider="kilo", **kwargs)


async def run_task_chain(
    prompt: str,
    *,
    chain: tuple[str, ...] = TASK_CHAIN,
    timeout: float = TASK_TIMEOUT_SECONDS,
    cwd: Path = ROOT_DIR,
    env: dict[str, str] | None = None,
    secrets: SecretRegistry | None = None,
    logger: logging.Logger | None = None,
    limit_registry: CliLimitRegistry | None = None,
) -> ProviderResponse:
    """Rulează lanțul OpenCode → Kilo → agy; sare peste CLI-urile cu limită activă (#214, #224)."""
    # Import local: commands.github depinde de commands.task, deci importul la nivel de modul ar fi circular.
    from commands.github import run_agy

    runners = {"opencode": run_opencode, "kilo": run_kilo, "agy": run_agy}
    rate_limited = False
    skipped_limited = False
    for provider in chain:
        if limit_registry is not None and limit_registry.is_limited(provider):
            skipped_limited = True
            if logger is not None:
                logger.warning(
                    "Sar peste %s: limită cunoscută (reîncercare peste ~%ds).",
                    provider,
                    int(limit_registry.remaining_seconds(provider)),
                )
            continue
        response = await runners[provider](
            prompt, timeout=timeout, cwd=cwd, env=env, secrets=secrets
        )
        if response.ok:
            if limit_registry is not None:
                limit_registry.record_success(provider)
            return response
        if response.status_code == 429:
            rate_limited = True
            if limit_registry is not None:
                limit_registry.record_limit(
                    provider,
                    reason=response.error or "rate-limit",
                    retry_after=response.retry_after
                    or extract_retry_after_seconds(response.error or ""),
                )
            if logger is not None:
                logger.warning("Limită zilnică la %s; încerc următorul provider.", provider)
            continue
        if response.error and response.error.endswith("nu este instalat"):
            if logger is not None:
                logger.warning("CLI %s lipsește; încerc următorul provider.", provider)
            continue
        return response
    if rate_limited or skipped_limited:
        # Fără retry_after spre dispatch: backoff-ul CLI stă în registru, nu în cooldown-ul global (#214).
        return ProviderResponse(ok=False, error="rate-limit", status_code=429)
    return ProviderResponse(ok=False, error=friendly_error_message())


def register(
    registry: CommandRegistry,
    *,
    role_text: str = "",
    provider_call: TaskProvider | None = None,
    cooldown: Cooldown,
    limits: ResourceLimits,
    secrets: SecretRegistry,
    logger: logging.Logger,
    dispatch: Callable = dispatch_message,
    chain: tuple[str, ...] | None = None,
    main_env: Path = MAIN_ENV,
    limit_registry: CliLimitRegistry | None = None,
) -> None:
    active_chain = chain if chain is not None else load_task_chain(main_env)
    active_limits = (
        limit_registry if limit_registry is not None else CliLimitRegistry(None, secrets=secrets)
    )

    async def default_chain(prompt: str) -> ProviderResponse:
        return await run_task_chain(
            prompt,
            chain=active_chain,
            secrets=secrets,
            logger=logger,
            limit_registry=active_limits,
        )

    call = provider_call or default_chain

    async def handler(content: str) -> str:
        parts = content.split(None, 1)
        prompt = parts[1].strip() if len(parts) > 1 else ""
        if not prompt:
            # #138: returnare timpurie fără dispatch_message → aplică aceeași gardă de cooldown.
            if not cooldown.allow():
                return ""
            return "⚠️ Folosește `!task <cerere>`, ex: `!task creează un issue pentru bugul X`."

        async def task_provider(raw_prompt: str) -> ProviderResponse:
            built = build_task_prompt(raw_prompt, role_text, limits.max_input_chars, secrets=secrets)
            return await call(built)

        result = await dispatch(
            prompt,
            provider_call=task_provider,
            cooldown=cooldown,
            max_input_chars=limits.max_input_chars,
            secrets=secrets,
            logger=logger,
        )
        if result.cooldown_extend is not None:
            cooldown.extend(result.cooldown_extend)
        return "\n".join(result.replies)

    registry.register(
        Command(
            name="task",
            handler=handler,
            description="rulează o cerere prin OpenCode → Kilo + tool-uri GitHub (tools/github.py)",
        )
    )
