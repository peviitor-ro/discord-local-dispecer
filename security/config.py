"""Sursă unică de adevăr pentru defaulturile și limitele de configurare (#34).

Parserele sunt pure (fără I/O și fără logging) și sunt folosite atât de runtime
(``ResourceLimits``, ``GroqConfig``), cât și de validatorul ``tests/check_config.py``.
"""

from __future__ import annotations

import math

DEFAULT_COOLDOWN_SECONDS = 2
DEFAULT_MAX_INPUT_CHARS = 8000
DEFAULT_TIMEOUT_SECONDS = 25
DEFAULT_MAX_OUTPUT_TOKENS = 4096

MIN_COOLDOWN_SECONDS = 0.0
MIN_MAX_INPUT_CHARS = 1
MIN_TIMEOUT_SECONDS = 0.1
MIN_MAX_OUTPUT_TOKENS = 1

# Praguri de avertisment pentru validator (nu schimbă ce acceptă runtime-ul).
WARN_COOLDOWN_SECONDS = 60.0
WARN_MAX_INPUT_CHARS = 8000
WARN_TIMEOUT_SECONDS = 120.0


def parse_numeric(raw: str | None, *, integer: bool = False) -> float | int | None:
    """Parsează un număr ASCII finit; ``None`` pentru gol sau invalid."""
    value = (raw or "").strip()
    if not value or not value.isascii():
        return None
    try:
        parsed = int(value) if integer else float(value)
    except ValueError:
        return None
    if integer:
        return parsed
    return parsed if math.isfinite(parsed) else None


def parse_float(raw: str | None, default: float, *, minimum: float) -> float:
    """Valoarea validă sau defaultul, folosind aceeași regulă ca validatorul."""
    parsed = parse_numeric(raw)
    return float(parsed) if parsed is not None and parsed >= minimum else float(default)


def parse_int(raw: str | None, default: int, *, minimum: int) -> int:
    """Valoarea validă sau defaultul, folosind aceeași regulă ca validatorul."""
    parsed = parse_numeric(raw, integer=True)
    return int(parsed) if parsed is not None and parsed >= minimum else default
