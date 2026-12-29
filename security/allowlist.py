"""Allowlist strict Discord: un singur canal, un singur utilizator, fără boturi/DM-uri."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from security.env import read_env_values

logger = logging.getLogger("discord_bridge.allowlist")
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
    return bool(raw) and raw.isascii() and raw.isdigit() and int(raw) > 0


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


def _mention_ids(items: object) -> set[int]:
    """Extrage ID-urile din ``message.mentions.users`` / ``.roles`` (obiecte sau int)."""
    ids: set[int] = set()
    for item in items or ():
        value = getattr(item, "id", item)
        if isinstance(value, int) and not isinstance(value, bool):
            ids.add(value)
        elif _is_id(value):
            ids.add(int(str(value).strip()))
    return ids


def _mention_parts(message: object) -> tuple[set[int], set[int]]:
    """Extrage (user_ids, role_ids) din ``discord.Message`` sau obiecte de test.

    În ``discord.py``, ``message.mentions`` e o listă de ``User``/``Member``,
    iar rolurile stau în ``message.role_mentions``; ``raw_mentions`` /
    ``raw_role_mentions`` sunt parse direct din conținut, deci funcționează
    și când rolul/utilizatorul nu e în cache-ul guild-ului (#83).
    """
    mentions = getattr(message, "mentions", None)
    if isinstance(mentions, (list, tuple, set)):
        users = _mention_ids(getattr(message, "raw_mentions", None) or mentions)
        roles = _mention_ids(
            getattr(message, "raw_role_mentions", None)
            or getattr(message, "role_mentions", ())
        )
        return users, roles
    if mentions is not None:
        # Compatibilitate cu obiectele care expun mentions.users / mentions.roles.
        return _mention_ids(getattr(mentions, "users", ())), _mention_ids(getattr(mentions, "roles", ()))
    return set(), set()


def is_addressed_to_bot(message: object, *, bot_id: int | None = None) -> bool:
    """Filtrare mențiuni explicite (#78): ignoră mesajele adresate altcuiva.

    Răspunde doar când nu există mențiuni, e menționat botul sau ``@everyone``/``@here``.
    Orice mențiune de rol (``<@&ID>``) sau de alt utilizator (``<@OTHER_ID>``)
    are prioritate și determină ignorarea mesajului, fără apel LLM/consum de cooldown.
    """
    users, roles = _mention_parts(message)
    if roles:
        return False
    if bot_id is not None:
        users.discard(bot_id)
    return not users
