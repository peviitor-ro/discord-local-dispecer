"""Registry minimal de comenzi pentru Discord Bridge (#5).

Pachetul ``commands`` conține implementările comenzilor agentului (!help, !check).
Acest registry permite înregistrarea și despatch-ul comenzilor fără dependențe
de ``discord.py``, astfel încât fluxul poate fi testat unitar.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable

CommandHandler = Callable[[str], Awaitable[str]]


@dataclass(frozen=True)
class Command:
    """O comandă înregistrată: nume, handler asincron, descriere scurtă."""

    name: str
    handler: CommandHandler
    description: str


class CommandRegistry:
    """Înregistrează comenzi și le despatch-ează după prefixul `!`."""

    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}

    def register(self, command: Command) -> None:
        self._commands[command.name] = command

    def get(self, name: str) -> Command | None:
        return self._commands.get(name)

    def list_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._commands))

    def list_descriptions(self) -> tuple[str, ...]:
        return tuple(
            f"!{name} — {cmd.description}" for name, cmd in sorted(self._commands.items())
        )
