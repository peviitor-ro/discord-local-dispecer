"""Comandă `!help` pentru Discord Bridge (#5).

Listează comenzile active și rolul agentului (din `rol_agent.info`, fără secrete).
"""

from __future__ import annotations

from commands.registry import Command, CommandRegistry

HELP_TITLE = "🤖 **Comenzi active:**"
ROLE_TITLE = "📋 **Rol agent:**"


def build_help_text(role_text: str, descriptions: tuple[str, ...]) -> str:
    lines = [HELP_TITLE]
    lines.extend(descriptions)
    lines.append("")
    lines.append(ROLE_TITLE)
    lines.append(role_text or "(rol neconfigurat)")
    return "\n".join(lines)


def register(registry: CommandRegistry, role_text: str) -> None:
    async def handler(content: str) -> str:
        return build_help_text(role_text, registry.list_descriptions())

    registry.register(
        Command(
            name="help",
            handler=handler,
            description="listează comenzile și rolul agentului",
        )
    )
