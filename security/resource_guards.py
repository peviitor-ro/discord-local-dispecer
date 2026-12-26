"""Gărzi de resurse pentru v0.0.2 (#3): cooldown, limită input, timeout/rate limit.

Modul pur Python (fără dependențe de rețea), extensibil în v1.0:
provider-ul Groq (#4) primește ``limits.timeout_seconds`` prin ``httpx.Timeout``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from security.config import (
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_TIMEOUT_SECONDS,
    MIN_COOLDOWN_SECONDS,
    MIN_MAX_INPUT_CHARS,
    MIN_TIMEOUT_SECONDS,
    parse_float,
    parse_int,
)
from security.env import read_env_values
from security.redaction import friendly_error_message

logger = logging.getLogger("discord_bridge.resource_guards")

MAX_BACKOFF_SECONDS = 60.0

TRUNCATION_NOTICE = "⚠️ Mesajul a fost tăiat la {max_chars} caractere (limită de input)."
TIMEOUT_MESSAGE = "⚠️ Cererea a expirat. Încearcă din nou în câteva secunde."
RATE_LIMIT_MESSAGE = "⚠️ Limita de cereri a fost atinsă. Încearcă din nou în câteva secunde."


@dataclass(frozen=True)
class ResourceLimits:
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_env(
        cls,
        main_env: Path | str,
        groq_env: Path | str,
    ) -> "ResourceLimits":
        """Citește limitele din .env / providers/groq.env, cu defaulturi sigure."""
        main_data = read_env_values(main_env)
        groq_data = read_env_values(groq_env)
        return cls(
            cooldown_seconds=parse_float(
                main_data.get("COOLDOWN_SECONDS"),
                DEFAULT_COOLDOWN_SECONDS,
                minimum=MIN_COOLDOWN_SECONDS,
            ),
            max_input_chars=parse_int(
                groq_data.get("MAX_INPUT_CHARS"),
                DEFAULT_MAX_INPUT_CHARS,
                minimum=MIN_MAX_INPUT_CHARS,
            ),
            timeout_seconds=parse_float(
                groq_data.get("TIMEOUT_SECONDS"),
                DEFAULT_TIMEOUT_SECONDS,
                minimum=MIN_TIMEOUT_SECONDS,
            ),
        )


class Cooldown:
    """Cooldown cu ceas monotonic (imun la ajustările NTP pe Raspberry Pi)."""

    def __init__(self, seconds: float, *, clock=None) -> None:
        self._seconds = max(0.0, seconds)
        self._clock = clock or time.monotonic
        self._last_allowed: float | None = None

    def allow(self) -> bool:
        """Aprobă și actualizează timestamp-ul, sau respinge fără call API."""
        now = self._clock()
        if self._last_allowed is not None and now - self._last_allowed < self._seconds:
            return False
        self._last_allowed = now
        return True

    def extend(self, seconds: float) -> None:
        """Extinde cooldown-ul **de la acum**, nu de la ultima aprobare (HTTP 429 retry-after).

        O cerere lentă (timeout, 429 tratat târziu) nu trebuie să consume din backoff:
        block-ul începe la momentul primirii răspunsului, indiferent cât a durat apelul.
        Extensii consecutive se acumulează fără să scurteze un backoff deja activ.
        """
        bounded = min(max(0.0, seconds), MAX_BACKOFF_SECONDS)
        if bounded <= 0.0:
            return
        now = self._clock()
        base = max(now, self._last_allowed) if self._last_allowed is not None else now
        self._last_allowed = base + bounded


def truncate_input(content: str, max_chars: int) -> tuple[str, bool]:
    """Taie inputul la ``max_chars``; returnează (text, a_fost_tăiat)."""
    limit = max(1, max_chars)
    if len(content) <= limit:
        return content, False
    return content[:limit], True


def is_timeout_exception(exc: BaseException) -> bool:
    """Recunoaște timeouts stdlib și din librării HTTP (httpx/aiohttp) fără import."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    return "timeout" in type(exc).__name__.lower()


def extract_status_code(exc_or_response: object) -> int | None:
    """Extrage codul HTTP dintr-o excepție sau un response, dacă există."""
    direct = getattr(exc_or_response, "status_code", None)
    if isinstance(direct, int):
        return direct
    response = getattr(exc_or_response, "response", None)
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def extract_retry_after(exc_or_response: object) -> float | None:
    """Extrage ``retry-after`` (secunde) dintr-o excepție sau un response HTTP."""
    response = getattr(exc_or_response, "response", exc_or_response)
    headers = getattr(response, "headers", None)
    get_header = getattr(headers, "get", None)
    if not callable(get_header):
        return None
    raw = get_header("retry-after")
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if 0.0 <= value <= MAX_BACKOFF_SECONDS else None


def safe_error_message(
    exc: BaseException,
    *,
    status_code: int | None = None,
) -> str:
    """Mesaj prietenos pentru Discord: fără stack trace, text brut sau secrete."""
    code = status_code if status_code is not None else extract_status_code(exc)
    if code == 429:
        return RATE_LIMIT_MESSAGE
    if is_timeout_exception(exc):
        return TIMEOUT_MESSAGE
    return friendly_error_message()
