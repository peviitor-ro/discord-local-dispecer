"""Dispecer de mesaje pentru Discord Bridge (#4): leagă gărzile de provider.

Logica e pur Python cu provider injectabil (fără import ``discord.py`` / rețea),
astfel încât fluxul complet (allowlist → cooldown → trunchiere → Groq → răspuns
Discord-safe) poate fi testat unitar.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Awaitable, Callable

from providers.groq import PROVIDER_NOT_CONFIGURED_MESSAGE, ProviderResponse
from security.redaction import SecretRegistry, friendly_error_message, redact_exception
from security.resource_guards import (
    RATE_LIMIT_MESSAGE,
    TIMEOUT_MESSAGE,
    TRUNCATION_NOTICE,
    extract_retry_after,
    safe_error_message,
    truncate_input,
)

DISCORD_MAX_CHARS = 1900  # sub limita de 2000 de caractere a Discord
MAX_REPLY_CHUNKS = 3
TRUNCATED_REPLY_NOTICE = "… (răspuns tăiat la limita Discord)"

# Singurele mesaje de eroare permise să ajungă pe Discord de la un provider.
# Orice alt text (inclusiv erori brute / stack trace / secrete) e înlocuit.
SAFE_ERROR_MESSAGES = frozenset(
    {
        TIMEOUT_MESSAGE,
        RATE_LIMIT_MESSAGE,
        PROVIDER_NOT_CONFIGURED_MESSAGE,
        friendly_error_message(),
    }
)

ProviderCall = Callable[[str], Awaitable[ProviderResponse]]


@dataclass(frozen=True)
class DispatchResult:
    replies: tuple[str, ...] = ()
    cooldown_extend: float | None = None


def split_for_discord(
    text: str,
    *,
    max_chars: int = DISCORD_MAX_CHARS,
    max_chunks: int = MAX_REPLY_CHUNKS,
) -> tuple[str, ...]:
    """Împarte un răspuns în bucăți sigure pentru Discord, cu limită de chunk-uri."""
    limit = max(1, max_chars)
    chunks: list[str] = []
    remaining = text
    while remaining and len(chunks) < max_chunks:
        if len(remaining) <= limit:
            chunks.append(remaining)
            remaining = ""
            break
        # Preferăm tăietura la newline / spațiu, pentru lizibilitate.
        cut = remaining.rfind("\n", 0, limit + 1)
        if cut < limit // 2:
            cut = remaining.rfind(" ", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()

    if remaining:
        suffix = "\n" + TRUNCATED_REPLY_NOTICE
        room = max(0, limit - len(suffix))
        if chunks:
            chunks[-1] = chunks[-1][:room].rstrip() + suffix
        else:
            chunks = [(TRUNCATED_REPLY_NOTICE[:limit])]
    return tuple(chunk for chunk in chunks if chunk)


def _safe_provider_error(error: str | None, status_code: int | None) -> str:
    if error in SAFE_ERROR_MESSAGES:
        return error  # type: ignore[return-value]
    if status_code == 429:
        return RATE_LIMIT_MESSAGE
    return friendly_error_message()


async def dispatch_message(
    content: str,
    *,
    provider_call: ProviderCall,
    cooldown: object,
    max_input_chars: int,
    secrets: SecretRegistry,
    logger: logging.Logger,
) -> DispatchResult:
    """Aplică cooldown-ul, trunchiază inputul și întoarce răspunsuri sigure."""
    allow = getattr(cooldown, "allow", None)
    if not callable(allow) or not allow():
        logger.debug("Mesaj ignorat: cooldown activ (fără conținut în log).")
        return DispatchResult()

    truncated_content, was_truncated = truncate_input(content, max_input_chars)
    replies: list[str] = []
    if was_truncated:
        replies.append(TRUNCATION_NOTICE.format(max_chars=max_input_chars))

    try:
        response = await provider_call(truncated_content)
    except Exception as exc:
        logger.error("Eroare la procesare: %s", redact_exception(exc, secrets))
        replies.append(safe_error_message(exc))
        return DispatchResult(tuple(replies), cooldown_extend=extract_retry_after(exc))

    ok = getattr(response, "ok", False)
    if ok:
        text = secrets.redact((getattr(response, "text", "") or "").strip())
        chunks = split_for_discord(text)
        replies.extend(chunks or (friendly_error_message(),))
        return DispatchResult(tuple(replies))

    error = getattr(response, "error", None)
    status_code = getattr(response, "status_code", None)
    retry_after = getattr(response, "retry_after", None)
    logger.error("Eroare provider: %s", secrets.redact(str(error or "necunoscută")))
    replies.append(_safe_provider_error(error if isinstance(error, str) else None, status_code))
    return DispatchResult(
        tuple(replies),
        cooldown_extend=retry_after if isinstance(retry_after, (int, float)) else None,
    )
