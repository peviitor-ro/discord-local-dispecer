"""Teste unitare pentru allowlist-ul strict (#1). Fără rețea, fără secrete reale."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from security.allowlist import Allowlist, is_message_allowed, load_allowlist

CHANNEL_ID = 123456789012345678
USER_ID = 987654321098765432


def make_message(*, channel_id=CHANNEL_ID, author_id=USER_ID, is_bot=False, channel_type=None,
                 guild=object(), content="mesaj de test care nu trebuie logat"):
    channel = SimpleNamespace(id=channel_id)
    if channel_type is not None:
        channel.type = SimpleNamespace(name=channel_type)
    return SimpleNamespace(
        channel=channel,
        author=SimpleNamespace(id=author_id, bot=is_bot),
        guild=guild,
        content=content,
    )


class AllowlistTests(unittest.TestCase):
    def setUp(self) -> None:
        self.allowlist = Allowlist(channel_id=CHANNEL_ID, user_id=USER_ID)

    def test_allowed_message(self) -> None:
        self.assertTrue(is_message_allowed(make_message(), self.allowlist))

    def test_bot_message_rejected_even_with_matching_ids(self) -> None:
        self.assertFalse(is_message_allowed(make_message(is_bot=True), self.allowlist))

    def test_other_user_rejected(self) -> None:
        self.assertFalse(is_message_allowed(make_message(author_id=111), self.allowlist))

    def test_other_channel_rejected(self) -> None:
        self.assertFalse(is_message_allowed(make_message(channel_id=222), self.allowlist))

    def test_dm_rejected(self) -> None:
        # DM direct: guild este None.
        self.assertFalse(is_message_allowed(make_message(guild=None), self.allowlist))
        # Tip canal DM, chiar dacă cineva ar furniza un guild (defensiv).
        self.assertFalse(is_message_allowed(
            make_message(channel_id=CHANNEL_ID, channel_type="dm"), self.allowlist
        ))
        self.assertFalse(is_message_allowed(
            make_message(channel_id=555, channel_type="private"), self.allowlist
        ))
        self.assertFalse(is_message_allowed(
            make_message(channel_id=CHANNEL_ID, channel_type="group"), self.allowlist
        ))

    def test_string_ids_rejected(self) -> None:
        self.assertFalse(self.allowlist.allows(
            channel_id=str(CHANNEL_ID), author_id=USER_ID, is_bot=False
        ))
        self.assertFalse(self.allowlist.allows(
            channel_id=CHANNEL_ID, author_id=str(USER_ID), is_bot=False
        ))

    def test_missing_attributes_rejected(self) -> None:
        self.assertFalse(is_message_allowed(SimpleNamespace(), self.allowlist))
        self.assertFalse(is_message_allowed(SimpleNamespace(channel=SimpleNamespace(id=CHANNEL_ID)),
                                            self.allowlist))

    def test_load_allowlist_converts_env_strings_to_int(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                f'DISCORD_TOKEN="dummy.token.value"\n'
                f'DISCORD_CHANNEL_ID="{CHANNEL_ID}"\n'
                f'DISCORD_USER_ID={USER_ID}\n',
                encoding="utf-8",
            )
            loaded = load_allowlist(env_file)
            self.assertEqual(loaded.channel_id, CHANNEL_ID)
            self.assertEqual(loaded.user_id, USER_ID)
            self.assertTrue(is_message_allowed(make_message(), loaded))

    def test_load_allowlist_rejects_non_numeric_without_echoing_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("DISCORD_CHANNEL_ID=not-an-id\n", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                load_allowlist(env_file)
            self.assertNotIn("not-an-id", str(ctx.exception))


    def test_load_allowlist_rejects_missing_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("DISCORD_CHANNEL_ID=123\n", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                load_allowlist(env_file)
            self.assertIn("DISCORD_USER_ID", str(ctx.exception))

    def test_load_allowlist_rejects_empty_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("DISCORD_CHANNEL_ID=123\nDISCORD_USER_ID=   \n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_allowlist(env_file)

    def test_load_allowlist_rejects_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                load_allowlist(Path(tmp) / "missing.env")


if __name__ == "__main__":
    unittest.main()
