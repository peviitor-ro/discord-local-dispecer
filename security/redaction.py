"""Redactare secrete pentru loguri și mesaje Discord (#2).

Extensibil în v1.0 către ``security/egress_guard.py``: toate ieșirile trec
prin ``SecretRegistry.redact()`` înainte de a atinge discul, journald sau Discord.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Iterable

from security.env import read_env_values

REDACTED = "***[BLOCKED_CREDENTIAL]***"

# Plase de siguranță pentru tokeni/chei care nu au fost încărcați din .env
_DISCORD_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}")
_GROQ_KEY_RE = re.compile(r"gsk_[A-Za-z0-9_-]{20,}")
_OPENROUTER_KEY_RE = re.compile(r"sk-or-v1-[A-Za-z0-9_-]{20,}")
_AGE_SECRET_KEY_RE = re.compile(r"AGE-SECRET-KEY-[0-9A-Za-z-]+")
_GITHUB_TOKEN_RE = re.compile(r"(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})")

_ENV_KEYS = (
    "DISCORD_TOKEN",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "GH_TOKEN",
    "GITHUB_TOKEN",
)


class SecretRegistry:
    """Valori exacte încărcate la pornire + pattern-uri generice."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Păstrăm orice valoare exactă non-goală (fără limită de lungime):
        # chiar și un secret scurt trebuie înlocuit, nu ignorat.
        cleaned = {s.strip() for s in secrets if s and s.strip()}
        # Înlocuim întâi cele mai lungi, ca să evităm suprapuneri parțiale.
        self._exact: tuple[str, ...] = tuple(sorted(cleaned, key=len, reverse=True))

    @classmethod
    def from_env(cls, *env_paths: Path | str) -> "SecretRegistry":
        secrets: list[str] = []
        for path in env_paths:
            data = read_env_values(path)
            for key in _ENV_KEYS:
                value = data.get(key)
                if value:
                    secrets.append(value)
        return cls(secrets)

    def redact(self, text: object) -> str:
        value = str(text)
        for secret in self._exact:
            value = value.replace(secret, REDACTED)
        value = _DISCORD_TOKEN_RE.sub(REDACTED, value)
        value = _GROQ_KEY_RE.sub(REDACTED, value)
        value = _OPENROUTER_KEY_RE.sub(REDACTED, value)
        value = _AGE_SECRET_KEY_RE.sub(REDACTED, value)
        value = _GITHUB_TOKEN_RE.sub(REDACTED, value)
        return value

    def redact_exception(self, exc: BaseException) -> str:
        """Text sigur pentru o excepție (log local / eroare fatală), fără secrete."""
        try:
            text = str(exc)
        except Exception:
            text = ""
        return self.redact(text or exc.__class__.__name__)


def redact_exception(exc: BaseException, registry: SecretRegistry) -> str:
    """Helper pentru apelarea redactării excepțiilor fără a expune mesajul brut."""
    return registry.redact_exception(exc)


def _sanitize_value(registry: SecretRegistry, value: object) -> object:
    """Redactează orice argument care poate conține text (inclusiv excepții)."""
    if isinstance(value, str):
        return registry.redact(value)
    if isinstance(value, BaseException):
        return registry.redact_exception(value)
    if isinstance(value, Mapping):
        return {k: _sanitize_value(registry, v) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(_sanitize_value(registry, v) for v in value)
    if isinstance(value, list):
        return [_sanitize_value(registry, v) for v in value]
    # Obiecte arbitrare: redactează reprezentarea textuală (păstrează int/float/bool pentru %d/%f).
    if isinstance(value, (int, float, bool)):
        return value
    try:
        return registry.redact(str(value))
    except Exception:
        return value


def sanitize_record(record: logging.LogRecord, registry: SecretRegistry) -> logging.LogRecord:
    """Curăță msg, args și traceback înainte de formatarea de către orice handler."""
    if isinstance(record.msg, str):
        record.msg = registry.redact(record.msg)
    elif record.msg is not None:
        try:
            record.msg = registry.redact(str(record.msg))
        except Exception:
            pass

    if record.args:
        record.args = _sanitize_value(registry, record.args)

    # Pre-formatăm exc_info aici ca exc_text să fie deja redactat înainte
    # ca vreun handler să scrie la disco / journald.
    if record.exc_info and record.exc_text is None:
        record.exc_text = logging.Formatter().formatException(record.exc_info)
    if record.exc_text:
        record.exc_text = registry.redact(record.exc_text)
    # Evită scurgerea mesajului brut al excepției prin traceback formatat ulterior.
    if record.exc_info is not None:
        record.exc_info = None
    if record.stack_info:
        record.stack_info = registry.redact(record.stack_info)
    return record


class SecretRedactionFilter(logging.Filter):
    """Filtru atașat handler-elor de logging existente."""

    def __init__(self, registry: SecretRegistry) -> None:
        super().__init__()
        self._registry = registry

    def filter(self, record: logging.LogRecord) -> bool:
        sanitize_record(record, self._registry)
        return True


def install_safe_record_factory(registry: SecretRegistry) -> None:
    """Plasă globală: redactează orice LogRecord, inclusiv pentru handler-e
    adăugate ulterior de librării terțe (httpx, aiohttp, discord.py).
    """
    previous = logging.getLogRecordFactory()
    if getattr(previous, "_secret_redaction_installed", False):
        # Reconfigurare fără a suprapune fabrici (ex. la reîncărcarea config-ului).
        previous._secret_redaction_registry = registry  # type: ignore[attr-defined]
        return

    def redacting_factory(*args: object, **kwargs: object) -> logging.LogRecord:
        active_registry = redacting_factory._secret_redaction_registry  # type: ignore[attr-defined]
        return sanitize_record(previous(*args, **kwargs), active_registry)

    redacting_factory._secret_redaction_installed = True  # type: ignore[attr-defined]
    redacting_factory._secret_redaction_registry = registry  # type: ignore[attr-defined]
    logging.setLogRecordFactory(redacting_factory)


def configure_safe_logging(registry: SecretRegistry, level: int = logging.INFO) -> SecretRedactionFilter:
    """Activează redactarea globală și pe root logger + toate handler-ele curente.

    Idempotent: elimină filtrele ``SecretRedactionFilter`` instalate anterior
    (pe root și pe handler-e) înainte de re-adaugare, astfel încât reconfigurarea
    nu acumulează filtre duplicate.
    """
    install_safe_record_factory(registry)
    logging.basicConfig(level=level)
    log_filter = SecretRedactionFilter(registry)
    root = logging.getLogger()
    root.setLevel(level)

    # Elimină filtrele instalate anterior de această funcție.
    root.filters = [f for f in root.filters if not isinstance(f, SecretRedactionFilter)]
    for handler in root.handlers:
        handler.filters = [f for f in handler.filters if not isinstance(f, SecretRedactionFilter)]

    root.addFilter(log_filter)
    for handler in root.handlers:
        handler.addFilter(log_filter)
    for candidate in logging.Logger.manager.loggerDict.values():
        if isinstance(candidate, logging.Logger):
            for handler in candidate.handlers:
                handler.filters = [f for f in handler.filters if not isinstance(f, SecretRedactionFilter)]
                handler.addFilter(log_filter)
    return log_filter


def friendly_error_message() -> str:
    """Mesaj prietenos pentru Discord: fără stack trace, fără text de eroare brut."""
    return "⚠️ A apărut o eroare temporară. Încearcă din nou mai târziu."
