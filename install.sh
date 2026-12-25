#!/usr/bin/env bash
set -e

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="$(basename "$PROJECT_DIR")"
CURRENT_USER="$(whoami)"

echo "=================================================="
echo "🏗️  Discord Local Dispecer — Installer v0.0.1"
echo "📁 Director: $PROJECT_DIR"
echo "👤 Utilizator: $CURRENT_USER"
echo "=================================================="

# 1. Instalare unelte de sistem (curl + uv)
if ! command -v curl >/dev/null 2>&1; then
    echo "📦 Instalare curl..."
    sudo apt-get update && sudo apt-get install -y curl
fi

if ! command -v uv >/dev/null 2>&1 && [ ! -f "$HOME/.local/bin/uv" ]; then
    echo "⚡ Instalare uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
else
    echo "✅ uv este deja instalat."
fi

UV_BIN="$(command -v uv || echo "$HOME/.local/bin/uv")"
UV_DIR="$(dirname "$UV_BIN")"

# 2. Creare arhitectură de foldere
echo "📂 Creare structură de directoare..."
mkdir -p "$PROJECT_DIR"/{commands,providers,tests,deploy}

# 3. Generare .gitignore
cat << 'INNER' > "$PROJECT_DIR/.gitignore"
.env
*.env
*.service
!*.env.example
!*.service.example
__pycache__/
*.py[cod]
workspace/
INNER

# 4. Generare șabloane .example
cat << 'INNER' > "$PROJECT_DIR/.env.example"
DISCORD_TOKEN=""
DISCORD_CHANNEL_ID=
DISCORD_USER_ID=
INNER

cat << 'INNER' > "$PROJECT_DIR/providers/groq.env.example"
GROQ_API_KEY=""
GROQ_MODEL="llama-3.3-70b-versatile"
MAX_INPUT_CHARS=24000
MAX_OUTPUT_TOKENS=4096
TIMEOUT_SECONDS=25
INNER

# 5. Generare fișiere locale .env (fără a suprascrie dacă există deja)
[ -f "$PROJECT_DIR/.env" ] || cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
[ -f "$PROJECT_DIR/providers/groq.env" ] || cp "$PROJECT_DIR/providers/groq.env.example" "$PROJECT_DIR/providers/groq.env"
chmod 600 "$PROJECT_DIR/.env" "$PROJECT_DIR/providers/groq.env"

# 6. Generare rol_agent.info (dacă nu există)
if [ ! -f "$PROJECT_DIR/rol_agent.info" ]; then
cat << 'INNER' > "$PROJECT_DIR/rol_agent.info"
Ești un asistent tehnic senior și dispecer de dezvoltare care rulează pe un Raspberry Pi.
Răspunde scurt, clar, la obiect și în limba română.
INNER
fi

# 7. Generare fișiere de inițializare pachete Python
touch "$PROJECT_DIR/commands/__init__.py"
touch "$PROJECT_DIR/providers/__init__.py"
touch "$PROJECT_DIR/tests/__init__.py"

# 8. Generare validator configurare: tests/check_config.py
cat << 'INNER' > "$PROJECT_DIR/tests/check_config.py"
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
        elif not channel_id.isdigit():
            errors.append(f"`DISCORD_CHANNEL_ID` trebuie să fie numeric (ai pus: `{channel_id}`).")

        user_id = (env_data.get("DISCORD_USER_ID") or "").strip()
        if not user_id:
            errors.append("Ai uitat să adaugi `DISCORD_USER_ID` în `.env`.")
        elif not user_id.isdigit():
            errors.append(f"`DISCORD_USER_ID` trebuie să fie numeric (ai pus: `{user_id}`).")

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
INNER

# 9. Generare stub discord-agent.py (v0.0.1 - verifică pornirea serviciului)
if [ ! -f "$PROJECT_DIR/discord-agent.py" ]; then
cat << 'INNER' > "$PROJECT_DIR/discord-agent.py"
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "python-dotenv",
# ]
# ///

import time

if __name__ == "__main__":
    print("[v0.0.1] Scheletul Discord Local Dispecer a pornit cu succes! Aștept logica v0.1 MVP...")
    while True:
        time.sleep(60)
INNER
fi

# 10. Generare șablon și fișier systemd
SERVICE_TEMPLATE="$PROJECT_DIR/deploy/discord-local-dispecer.service.example"
SERVICE_FILE="$PROJECT_DIR/deploy/${SERVICE_NAME}.service"

cat << 'INNER' > "$SERVICE_TEMPLATE"
[Unit]
Description=Discord Local Dispecer (__SERVICE_NAME__)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=__USER__
WorkingDirectory=__PROJECT_PATH__
Environment="PATH=__UV_DIR__:/usr/local/bin:/usr/bin:/bin"
ExecStartPre=__UV_BIN__ run __PROJECT_PATH__/tests/check_config.py
ExecStart=__UV_BIN__ run __PROJECT_PATH__/discord-agent.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
INNER

sed -e "s|__SERVICE_NAME__|$SERVICE_NAME|g" \
    -e "s|__USER__|$CURRENT_USER|g" \
    -e "s|__PROJECT_PATH__|$PROJECT_DIR|g" \
    -e "s|__UV_DIR__|$UV_DIR|g" \
    -e "s|__UV_BIN__|$UV_BIN|g" \
    "$SERVICE_TEMPLATE" > "$SERVICE_FILE"

# 11. Pre-sincronizare dependențe uv și rulare check inițial
echo "🐍 Pregătire mediu Python..."
"$UV_BIN" sync --script "$PROJECT_DIR/tests/check_config.py"
"$UV_BIN" sync --script "$PROJECT_DIR/discord-agent.py"

echo ""
echo "🔍 Rezultat verificare inițială:"
"$UV_BIN" run "$PROJECT_DIR/tests/check_config.py" || true

echo "=================================================="
echo "✅ Instalare v0.0.1 finalizată!"
echo "👉 Următorii pași:"
echo "   1. Completează cheile în .env și providers/groq.env"
echo "   2. Rulează: uv run tests/check_config.py"
echo "   3. Instalează serviciul:"
echo "      sudo cp $SERVICE_FILE /etc/systemd/system/"
echo "      sudo systemctl daemon-reload && sudo systemctl enable --now $SERVICE_NAME"
echo "=================================================="
