# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "python-dotenv",
# ]
# ///

import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT_DIR = Path(__file__).resolve().parent.parent
MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = ROOT_DIR / "providers" / "groq.env"
ROLE_FILE = ROOT_DIR / "rol_agent.info"


def run_config_checks() -> tuple[bool, list[str], list[str]]:
    errors = []
    warnings = []

    if not MAIN_ENV.exists():
        errors.append("Lipsește fișierul `.env`.")
    else:
        env_data = dotenv_values(MAIN_ENV)
        if not (env_data.get("DISCORD_TOKEN") or "").strip():
            errors.append("Ai uitat să adaugi `DISCORD_TOKEN` în `.env`.")

        channel_id = (env_data.get("DISCORD_CHANNEL_ID") or "").strip()
        if not channel_id:
            errors.append("Ai uitat să adaugi `DISCORD_CHANNEL_ID` în `.env`.")
        elif not (channel_id.isascii() and channel_id.isdigit()):
            errors.append("`DISCORD_CHANNEL_ID` trebuie să fie un ID numeric valid (doar cifre).")

        user_id = (env_data.get("DISCORD_USER_ID") or "").strip()
        if not user_id:
            errors.append("Ai uitat să adaugi `DISCORD_USER_ID` în `.env`.")
        elif not (user_id.isascii() and user_id.isdigit()):
            errors.append("`DISCORD_USER_ID` trebuie să fie un ID numeric valid (doar cifre).")

    if not GROQ_ENV.exists():
        errors.append("Lipsește fișierul `providers/groq.env`.")
    else:
        groq_data = dotenv_values(GROQ_ENV)
        if not (groq_data.get("GROQ_API_KEY") or "").strip():
            errors.append("Ai uitat să adaugi `GROQ_API_KEY` în `providers/groq.env`.")

    if not ROLE_FILE.exists() or not ROLE_FILE.read_text(encoding="utf-8").strip():
        warnings.append("Fișierul `rol_agent.info` este gol.")

    return (len(errors) == 0), errors, warnings


def format_report(is_valid: bool, errors: list[str], warnings: list[str]) -> str:
    lines = []
    for w in warnings:
        lines.append(f"⚠️  ATENȚIE: {w}")
    if not is_valid:
        lines.append("❌ CONFIGURARE INCOMPLETĂ:")
        for idx, err in enumerate(errors, 1):
            lines.append(f"   {idx}. {err}")
    else:
        lines.append("✅ Toate verificările de configurare sunt OK!")
    return "\n".join(lines)


if __name__ == "__main__":
    ok, errs, warns = run_config_checks()
    print("\n" + format_report(ok, errs, warns) + "\n")
    sys.exit(0 if ok else 1)
