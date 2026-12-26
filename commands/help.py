"""Comandă `!help` pentru Discord Bridge (#5).

Listează comenzile active și rolul agentului (din `rol_agent.info`, fără secrete).
Rolul este redactat înainte de a fi trimis pe Discord, astfel încât secretele
posibile din rol_agent.info nu ajung niciodată pe canal.
"""

from __future__ import annotations

from commands.registry import Command, CommandRegistry
from security.redaction import SecretRegistry

HELP_TITLE = "🤖 **Comenzi active:**"
ROLE_TITLE = "📋 **Rol agent:**"


def build_help_text(role_text: str, *, secrets: SecretRegistry, descriptions: tuple[str, ...]) -> str:
    lines = [HELP_TITLE]
    lines.extend(descriptions)
    lines.append("")
    lines.append(ROLE_TITLE)
    lines.append(secrets.redact(role_text or "(rol neconfigurat)"))
    return "\n".join(lines)


def register(registry: CommandRegistry, role_text: str, *, secrets: SecretRegistry) -> None:
    async def handler(content: str) -> str:
        return build_help_text(role_text, secrets=secrets, descriptions=registry.list_descriptions())

    registry.register(
        Command(
            name="help",
            handler=handler,
            description="listează comenzile și rolul agentului",
        )
    )
