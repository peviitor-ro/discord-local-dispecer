"""Allowlist strict Discord: un singur canal, un singur utilizator, fără boturi/DM-uri."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from security.env import read_env_values

logger = logging.getLogger("discord_local_dispecer.allowlist")
ROOT_DIR = Path(__file__).resolve().parent.parent
MAIN_ENV = ROOT_DIR / ".env"


def _parse_id(raw: str | None, name: str) -> int:
    """Convertește explicit un ID din .env (str) în int, fără să afișeze valoarea."""
    value = (raw or "").strip()
    if not _is_id(value):
        raise ValueError(f"`{name}` trebuie să fie un ID numeric valid în .env")
    return int(value)


def _is_id(value: object) -> bool:
    """Verifică dacă valoarea este un ID numeric valid, fără a ridica excepții."""
    if isinstance(value, bool):
        return False
    raw = str(value or "").strip()
    return bool(raw) and raw.isascii() and raw.isdigit()


@dataclass(frozen=True)
class Allowlist:
    channel_id: int
    user_id: int

    def allows(self, *, channel_id: object, author_id: object, is_bot: object = False) -> bool:
        """Aprobă doar mesaje non-bot de la userul permis, în canalul permis."""
        if bool(is_bot):
            return False
        if not isinstance(channel_id, int) or not isinstance(author_id, int):
            return False
        if not _is_id(channel_id) or not _is_id(author_id):
            return False
        return channel_id == self.channel_id and author_id == self.user_id

    def allows_message(self, message: object) -> bool:
        """Verifică un obiect de tip discord.Message fără să depindă de clasă."""
        author = getattr(message, "author", None)
        channel = getattr(message, "channel", None)
        if author is None or channel is None:
            return False

        # DM / group DM / contexte fără guild: ignorate silențios.
        guild = getattr(message, "guild", "missing")
        if guild is None:
            return False

        channel_type = getattr(channel, "type", None)
        if channel_type is not None:
            type_name = getattr(channel_type, "name", str(channel_type)).lower()
            if "dm" in type_name or "private" in type_name or "group" in type_name:
                return False

        return self.allows(
            channel_id=getattr(channel, "id", None),
            author_id=getattr(author, "id", None),
            is_bot=getattr(author, "bot", False),
        )


def load_allowlist(env_path: Path | str | None = None) -> Allowlist:
    """Încarcă și convertește DISCORD_CHANNEL_ID / DISCORD_USER_ID la int."""
    data = read_env_values(env_path or MAIN_ENV)
    return Allowlist(
        channel_id=_parse_id(data.get("DISCORD_CHANNEL_ID"), "DISCORD_CHANNEL_ID"),
        user_id=_parse_id(data.get("DISCORD_USER_ID"), "DISCORD_USER_ID"),
    )


def is_message_allowed(message: object, allowlist: Allowlist) -> bool:
    """Guard unic la intrare: tot ce e în afara allowlist-ului e ignorat silențios."""
    allowed = allowlist.allows_message(message)
    if not allowed:
        logger.debug("Mesaj ignorat de allowlist (fără conținut sau secrete în log).")
    return allowed
