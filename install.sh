#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
ulimit -c 0 2>/dev/null || true

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="$(basename "$PROJECT_DIR")"
CURRENT_USER="$(whoami)"

# ── Igienă de secrete ─────────────────────────────────────────────────────────
# Valorile trăiesc DOAR în memoria acestui proces Bash: nu sunt exportate,
# nu apar în argv, nu sunt afișate și sunt șterse la ieșire (EXIT/INT/TERM).
_SECRET_DISCORD_TOKEN=""
_SECRET_GROQ_API_KEY=""

cleanup_secrets() {
    unset _SECRET_DISCORD_TOKEN _SECRET_GROQ_API_KEY
}
trap cleanup_secrets EXIT INT TERM

# Plasă de siguranță pentru output-ul comenzilor externe (curl, uv etc.).
# Pattern-urile statice sunt date la sed; valorile exacte ale secretelor sunt
# înlocuite DOAR în Bash, ca să nu ajungă niciodată în argv-ul unui proces copil.
redact_stream() {
    local static_expr='s/[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}/***[BLOCKED_CREDENTIAL]***/g; s/gsk_[A-Za-z0-9_-]{20,}/***[BLOCKED_CREDENTIAL]***/g'
    local line=""
    sed -E "$static_expr" | while IFS= read -r line || [ -n "$line" ]; do
        if [ -n "${_SECRET_DISCORD_TOKEN:-}" ]; then
            line="${line//"$_SECRET_DISCORD_TOKEN"/***[BLOCKED_CREDENTIAL]***}"
        fi
        if [ -n "${_SECRET_GROQ_API_KEY:-}" ]; then
            line="${line//"$_SECRET_GROQ_API_KEY"/***[BLOCKED_CREDENTIAL]***}"
        fi
        printf '%s\n' "$line"
    done
}

assert_secrets_untracked() {
    if git -C "$PROJECT_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        local f=""
        for f in .env providers/groq.env; do
            if git -C "$PROJECT_DIR" ls-files --error-unmatch "$f" >/dev/null 2>&1; then
                echo "❌ REFUZ INSTALAREA: '$f' este urmărit de Git!" >&2
                echo "   Resetează imediat cheile și elimină fișierul din istoric înainte de a continua." >&2
                exit 1
            fi
        done
    fi
}

# Mod interactiv DOAR cu TTY real; un agent / LLM / CI cu stdin capturat
# nu poate introduce sau citi niciun secret.
INTERACTIVE=0
FORCE_RENEW=0
NON_INTERACTIVE=0
VERSION_SWITCH=0
VERSION_TARGET=""
VERSION_YES=0
for arg in "$@"; do
    case "$arg" in
        --non-interactive)
            NON_INTERACTIVE=1
            ;;
        --renew|--reconfigure)
            FORCE_RENEW=1
            ;;
        --yes)
            VERSION_YES=1
            ;;
        --version=*)
            VERSION_SWITCH=1
            VERSION_TARGET="${arg#--version=}"
            ;;
        --version)
            VERSION_SWITCH=1
            ;;
        -version)
            VERSION_SWITCH=1
            ;;
        --help|-h)
            echo "Utilizare: ./install.sh [--non-interactive | --renew | --version <v0.0.1|v0.0.2|latest> [--yes]]"
            echo "  (implicit)         completează doar cheile goale, păstrează restul"
            echo "  --renew            reîntreabă toate valorile (inclusiv rolul agentului); ENTER = păstrează cea veche"
            echo "                     (alias: --reconfigure; necesită terminal real / TTY)"
            echo "  --non-interactive  nu cere secrete, generează doar structura și șabloanele"
            echo "  --version          schimbă versiunea bootstrap-ului (clean slate, distructiv)"
            echo "                     necesită TTY real sau --yes; incompatibil cu --renew / --non-interactive"
            echo "  --yes              confirmă automat operațiunile distructive (fără prompt interactiv)"
            exit 0
            ;;
        *)
            echo "❌ Opțiune necunoscută: $arg" >&2
            exit 2
            ;;
    esac
done

if [ "$NON_INTERACTIVE" -eq 1 ] && [ "$FORCE_RENEW" -eq 1 ]; then
    echo "❌ --renew și --non-interactive nu pot fi folosite împreună." >&2
    exit 2
fi

if [ "$VERSION_SWITCH" -eq 1 ] && { [ "$FORCE_RENEW" -eq 1 ] || [ "$NON_INTERACTIVE" -eq 1 ]; } && [ "$VERSION_YES" -eq 0 ]; then
    echo "❌ --version este incompatibil cu --renew sau --non-interactive fără --yes." >&2
    exit 2
fi

if [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ] && [ -t 1 ] && [ "${TERM:-dumb}" != "dumb" ]; then
    INTERACTIVE=1
fi

if [ "$FORCE_RENEW" -eq 1 ] && [ "$INTERACTIVE" -ne 1 ]; then
    echo "❌ --renew necesită un terminal real (TTY), pentru a nu expune secrete către un agent/LLM/CI." >&2
    exit 1
fi

if [ "$VERSION_SWITCH" -eq 1 ] && [ "$INTERACTIVE" -ne 1 ] && [ "$VERSION_YES" -eq 0 ]; then
    echo "❌ --version necesită un terminal real (TTY) sau --yes, pentru a nu expuse secrete către un agent/LLM/CI." >&2
    exit 1
fi

if [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ] && [ -t 1 ] && [ "${TERM:-dumb}" != "dumb" ]; then
    INTERACTIVE=1
fi

if [ "$FORCE_RENEW" -eq 1 ] && [ "$INTERACTIVE" -ne 1 ]; then
    echo "❌ --renew necesită un terminal real (TTY), pentru a nu expune secrete către un agent/LLM/CI." >&2
    exit 1
fi

env_key_empty() {
    local file="$1" key="$2" line="" val=""
    [ -f "$file" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            "$key"=*)
                val="${line#*=}"
                val="${val#\"}" ; val="${val%\"}"
                val="${val#\'}" ; val="${val%\'}"
                [ -z "$(printf '%s' "$val" | tr -d '[:space:]')" ]
                return $?
                ;;
        esac
    done < "$file"
    return 0
}

# Scrie o valoare fără s-o pună în argv-ul niciunui proces copil și fără s-o afișeze.
set_env_var() {
    local file="$1" key="$2" value="$3" content="" new_content="" line="" found=0
    umask 077
    [ -f "$file" ] || : > "$file"
    chmod 600 "$file"
    content="$(cat "$file")"
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            "$key"=*)
                new_content+="$key=$value"$'\n'
                found=1
                ;;
            *)
                new_content+="$line"$'\n'
                ;;
        esac
    done <<< "$content"
    if [ "$found" -eq 0 ]; then
        new_content+="$key=$value"$'\n'
    fi
    printf '%s' "$new_content" > "$file"
    chmod 600 "$file"
    unset content new_content line
}

prompt_secret() {
    local key="$1" file="$2" instructions="$3" value="" has_current=0
    if env_key_empty "$file" "$key"; then
        has_current=0
    else
        has_current=1
    fi
    if [ "$has_current" -eq 1 ] && [ "$FORCE_RENEW" -eq 0 ]; then
        echo "   ✅ $key este deja configurat (păstrat, neafișat)."
        return 0
    fi
    printf '\n%s\n' "$instructions"
    if [ "$has_current" -eq 1 ]; then
        printf '🔐 %s (ENTER = păstrez valoarea actuală; nu se afișează): ' "$key"
    else
        printf '🔐 %s (nu se afișează; ENTER ca să sari): ' "$key"
    fi
    if ! read -rs value; then value=""; fi
    printf '\n'
    if [ -n "$value" ]; then
        set_env_var "$file" "$key" "$value"
        case "$key" in
            DISCORD_TOKEN) _SECRET_DISCORD_TOKEN="$value" ;;
            GROQ_API_KEY)  _SECRET_GROQ_API_KEY="$value" ;;
        esac
        echo "   ✅ $key salvat (mod 600, neafișat)."
    elif [ "$has_current" -eq 1 ]; then
        echo "   ⏭️  $key păstrat (neschimbat, neafișat)."
    else
        echo "   ⏭️  $key lăsat gol."
    fi
    unset value
}

prompt_value() {
    local key="$1" file="$2" default="$3" instructions="$4" numeric="${5:-0}" value="" has_current=0
    if env_key_empty "$file" "$key"; then
        has_current=0
    else
        has_current=1
    fi
    if [ "$has_current" -eq 1 ] && [ "$FORCE_RENEW" -eq 0 ]; then
        echo "   ✅ $key este deja configurat (păstrat, neafișat)."
        return 0
    fi
    printf '\n%s\n' "$instructions"
    while :; do
        if [ "$has_current" -eq 1 ]; then
            printf '➡️  %s (ENTER = păstrez valoarea actuală, neafișată): ' "$key"
        else
            printf '➡️  %s [%s]: ' "$key" "$default"
        fi
        if ! read -r value; then value=""; fi
        if [ -z "$value" ]; then
            if [ "$has_current" -eq 1 ]; then
                echo "   ⏭️  $key păstrat (neschimbat, neafișat)."
                unset value
                return 0
            fi
            value="$default"
        fi
        if [ "$numeric" = "1" ] && [[ ! "$value" =~ ^[0-9]+$ ]]; then
            echo "   ❌ $key trebuie să conțină doar cifre (valoarea nu este afișată). Încearcă din nou."
            continue
        fi
        break
    done
    set_env_var "$file" "$key" "$value"
    echo "   ✅ $key salvat."
    unset value
}

echo "=================================================="
echo "🏗️  Discord Bridge — Installer v0.0.2"
echo "📁 Director: $PROJECT_DIR"
echo "👤 Utilizator: $CURRENT_USER"
echo "=================================================="

assert_secrets_untracked

# ── Selector de versiune (clean slate, distructiv) ─────────────────────────────
switch_version() {
    local target="$1" raw_base="https://raw.githubusercontent.com/peviitor-ro/discord-local-dispecer"
    local src_base="https://codeload.github.com/peviitor-ro/discord-local-dispecer/tar.gz/refs/tags"
    local ref="" tag_files="install.sh README.md LICENSE" f="" tmpdir="" tree="" local_tag=0

    # Resolvează versiunea: tag local → git archive; altfel GitHub; latest → main (bootstrap)
    if git -C "$PROJECT_DIR" rev-parse --verify --quiet "refs/tags/$target" >/dev/null 2>&1; then
        local_tag=1
        ref="$target"
    elif [ "$target" = "latest" ]; then
        ref="main"
    else
        echo "❌ Versiune necunoscută: '$target'. Folosește v0.0.1, v0.0.2 sau latest." >&2
        return 1
    fi

    if [ "$VERSION_YES" -eq 0 ] && [ "$INTERACTIVE" -eq 1 ]; then
        echo ""
        echo "⚠️  Se șterg TOATE fișierele locale, inclusiv .env și providers/groq.env."
        echo "    Sursa: $ref ($raw_base/$ref/...). Nu se păstrează nimic din configurarea veche."
        printf '🔐 Sigur? [y/N]: '
        if ! read -r confirm; then confirm=""; fi
        case "$confirm" in
            y|Y) ;;
            *) echo "Anulat."; return 1 ;;
        esac
    fi

    tmpdir="$(mktemp -d)"
    tree="$tmpdir/tree"
    mkdir -p "$tree"
    if [ "$target" = "latest" ]; then
        # latest: doar bootstrap-ul de pe main; installerul lui generează restul (neschimbat)
        for f in $tag_files; do
            curl -LsSf "$raw_base/$ref/$f" 2>&1 | redact_stream > "$tree/$f" || true
        done
    elif [ "$local_tag" -eq 1 ]; then
        # tag local: arborele complet, offline (install.sh-ul tag-ului are nevoie de codul sursă)
        git -C "$PROJECT_DIR" archive "$target" | tar -x -C "$tree" || {
            echo "❌ Nu pot extrage tag-ul $target." >&2
            rm -rf "$tmpdir"
            return 1
        }
    else
        curl -LsSf "$src_base/$target" -o "$tmpdir/src.tar.gz" || {
            echo "❌ Nu pot descărca tag-ul $target." >&2
            rm -rf "$tmpdir"
            return 1
        }
        tar -xzf "$tmpdir/src.tar.gz" -C "$tree" --strip-components=1 || {
            echo "❌ Nu pot extrage arhiva tag-ului $target." >&2
            rm -rf "$tmpdir"
            return 1
        }
    fi

    # Verifică sursa înainte de clean slate
    for f in $tag_files; do
        if [ ! -s "$tree/$f" ]; then
            echo "❌ Fișierul $f este gol sau lipsă din sursa $ref." >&2
            rm -rf "$tmpdir"
            return 1
        fi
    done

    # Clean slate: șterge tot local, mai puțin .git
    find "$PROJECT_DIR" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} + 2>/dev/null || true

    # Aplică sursa și rulează installerul versiunii cerute (simetric cu latest)
    cp -a "$tree/." "$PROJECT_DIR/"
    rm -rf "$tmpdir"

    echo "✅ Versiunea $ref aplicată."
    echo "🔄 Rulare automată a installerului acestei versiuni..."
    exec bash "$PROJECT_DIR/install.sh"
}

if [ "$VERSION_SWITCH" -eq 1 ]; then
    if [ -z "$VERSION_TARGET" ]; then
        echo "❌ --version necesită o valoare: v0.0.1 | v0.0.2 | latest" >&2
        exit 2
    fi
    switch_version "$VERSION_TARGET" || exit 1
    exit 0
fi

# 1. Instalare unelte de sistem (curl + uv)
if ! command -v curl >/dev/null 2>&1; then
    echo "📦 Instalare curl..."
    sudo apt-get update 2>&1 | redact_stream
    sudo apt-get install -y curl 2>&1 | redact_stream
fi

if ! command -v uv >/dev/null 2>&1 && [ ! -f "$HOME/.local/bin/uv" ]; then
    echo "⚡ Instalare uv..."
    uv_script="$(curl -LsSf https://astral.sh/uv/install.sh 2>&1 | redact_stream)"
    printf '%s\n' "$uv_script" | sh
    unset uv_script
    export PATH="$HOME/.local/bin:$PATH"
else
    echo "✅ uv este deja instalat."
fi

UV_BIN="$(command -v uv || echo "$HOME/.local/bin/uv")"
UV_DIR="$(dirname "$UV_BIN")"
MAIN_ENV_FILE="$PROJECT_DIR/.env"
GROQ_ENV_FILE="$PROJECT_DIR/providers/groq.env"

# 2. Creare arhitectură de foldere
echo "📂 Creare structură de directoare..."
mkdir -p "$PROJECT_DIR"/{commands,providers,security,tests,deploy}

# 3. Generare .gitignore (nu suprascrie dacă există)
if [ ! -f "$PROJECT_DIR/.gitignore" ]; then
cat << 'INNER' > "$PROJECT_DIR/.gitignore"
.env
*.env
*.service
!*.env.example
!*.service.example
__pycache__/
*.py[cod]
workspace/
.uv-cache/
.venv/
uv.lock
INNER
fi

# 4. Generare șabloane .example (fără valori reale; sursa de adevăr e în repo)
if [ ! -f "$PROJECT_DIR/.env.example" ]; then
cat << 'INNER' > "$PROJECT_DIR/.env.example"
DISCORD_TOKEN=""
DISCORD_CHANNEL_ID=
DISCORD_USER_ID=
COOLDOWN_SECONDS=2
INNER
fi

if [ ! -f "$PROJECT_DIR/providers/groq.env.example" ]; then
cat << 'INNER' > "$PROJECT_DIR/providers/groq.env.example"
GROQ_API_KEY=""
GROQ_MODEL="openai/gpt-oss-120b"
MAX_INPUT_CHARS=8000
MAX_OUTPUT_TOKENS=4096
TIMEOUT_SECONDS=25
INNER
fi

# 5. Generare fișiere locale .env (fără a suprascrie dacă există deja)
FRESH_INSTALL=0
[ -f "$MAIN_ENV_FILE" ] || FRESH_INSTALL=1
[ -f "$MAIN_ENV_FILE" ] || cp "$PROJECT_DIR/.env.example" "$MAIN_ENV_FILE"
[ -f "$GROQ_ENV_FILE" ] || cp "$PROJECT_DIR/providers/groq.env.example" "$GROQ_ENV_FILE"
chmod 600 "$MAIN_ENV_FILE" "$GROQ_ENV_FILE"

# 5a. Generare rol_agent.info (dacă lipsește sau e gol); nu suprascrie o instalare existentă
ROLE_PROMPT_NEEDED=0
if [ ! -s "$PROJECT_DIR/rol_agent.info" ]; then
    ROLE_PROMPT_NEEDED=1
cat << 'INNER' > "$PROJECT_DIR/rol_agent.info"
Ești un asistent tehnic senior și dispecer de dezvoltare care rulează pe un Raspberry Pi.
Răspunde scurt, clar, la obiect și în limba română.
INNER
    chmod 600 "$PROJECT_DIR/rol_agent.info"
fi

# 5b. Configurare ghidată (doar în TTY real; niciodată prin agent/LLM/CI)
if [ "$INTERACTIVE" -eq 1 ]; then
    echo ""
    if [ "$FORCE_RENEW" -eq 1 ]; then
        echo "🔧 Re-configurare ghidată (--renew): ENTER la orice pas păstrează valoarea veche."
    else
        echo "🔧 Configurare ghidată:"
    fi
    echo "   ⚠️  NU lipi aceste valori în chat, GitHub Issue sau către vreun LLM/AI."
    echo "   ⚠️  Dacă le-ai partajat deja, resetează-le imediat (Developer Portal / Groq Console)."

    prompt_secret "DISCORD_TOKEN" "$MAIN_ENV_FILE" \
        "1) DISCORD_TOKEN — Discord Developer Portal → Application → Bot → Reset Token."

    prompt_value "DISCORD_CHANNEL_ID" "$MAIN_ENV_FILE" "0" \
        "2) DISCORD_CHANNEL_ID — Discord: Settings → Advanced → Developer Mode ON → right-click pe canal → Copy Channel ID." "1"

    prompt_value "DISCORD_USER_ID" "$MAIN_ENV_FILE" "0" \
        "3) DISCORD_USER_ID — cu Developer Mode ON → right-click pe propriul avatar → Copy User ID." "1"

    prompt_secret "GROQ_API_KEY" "$GROQ_ENV_FILE" \
        "4) GROQ_API_KEY — https://console.groq.com/keys → Create API Key."

    prompt_value "COOLDOWN_SECONDS" "$MAIN_ENV_FILE" "2" \
        "5) COOLDOWN_SECONDS — interval minim între mesaje (anti-spam), implicit 2 secunde." "1"

    # Rolul agentului: la instalare sau --renew; ENTER păstrează defaultul / rolul curent.
    if [ "$FORCE_RENEW" -eq 1 ] || [ "$FRESH_INSTALL" -eq 1 ] || [ "$ROLE_PROMPT_NEEDED" -eq 1 ]; then
        printf '\n%s\n' "6) Rolul agentului (rol_agent.info) — system prompt folosit la fiecare răspuns și afișat de !help."
        if [ "$FORCE_RENEW" -eq 1 ] && [ "$ROLE_PROMPT_NEEDED" -eq 0 ]; then
            printf '➡️  Rol nou (ENTER = păstrez rolul actual, neafișat): '
        else
            printf '➡️  Rol [implicit: asistent tehnic senior, română]: '
        fi
        if ! read -r role_value; then role_value=""; fi
        if [ -n "$(printf '%s' "$role_value" | tr -d '[:space:]')" ]; then
            umask 077
            printf '%s\n' "$role_value" > "$PROJECT_DIR/rol_agent.info"
            chmod 600 "$PROJECT_DIR/rol_agent.info"
            echo "   ✅ Rolul a fost salvat în rol_agent.info (mod 600, neafișat)."
        else
            echo "   ⏭️  Rolul rămâne la valoarea implicită / actuală (neschimbat)."
        fi
        unset role_value
    else
        echo "   ✅ rol_agent.info existent (păstrat, neafișat)."
    fi
else
    echo "ℹ️  Mod non-interactiv (fără TTY): nu am citit niciun secret."
fi

# 7. Generare fișiere de inițializare pachete Python
touch "$PROJECT_DIR/commands/__init__.py"
touch "$PROJECT_DIR/providers/__init__.py"
touch "$PROJECT_DIR/tests/__init__.py"
mkdir -p "$PROJECT_DIR/security"
touch "$PROJECT_DIR/security/__init__.py"

# Modulele security/ și providers/groq.py sunt sursa de adevăr din repo.
# install.sh nu le suprascrie; verificăm doar prezența pe instalări incomplete.
for required in discord-agent.py security/config.py security/env.py security/allowlist.py security/redaction.py security/resource_guards.py providers/groq.py commands/dispatch.py commands/__init__.py commands/registry.py commands/help.py commands/check.py; do
    if [ ! -f "$PROJECT_DIR/$required" ]; then
        echo "⚠️  Lipsă: $required (repo incomplet). Re-clonează repository-ul sau restaurează fișierul."
    fi
done

# 8. Generare validator configurare: tests/check_config.py (nu suprascrie dacă există)
if [ ! -f "$PROJECT_DIR/tests/check_config.py" ]; then
cat << 'INNER' > "$PROJECT_DIR/tests/check_config.py"
# /// script
# requires-python = ">=3.11"
# ///

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from security.config import (  # noqa: E402
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_TIMEOUT_SECONDS,
    MIN_COOLDOWN_SECONDS,
    MIN_MAX_INPUT_CHARS,
    MIN_TIMEOUT_SECONDS,
    WARN_COOLDOWN_SECONDS,
    WARN_MAX_INPUT_CHARS,
    WARN_TIMEOUT_SECONDS,
    parse_numeric,
)
from security.env import read_env_values  # noqa: E402

MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = ROOT_DIR / "providers" / "groq.env"
ROLE_FILE = ROOT_DIR / "rol_agent.info"


def _check_limit(
    data: dict[str, str | None],
    key: str,
    file_label: str,
    *,
    default: float | int,
    minimum: float | int,
    maximum_warning: float | int | None = None,
    integer: bool = False,
    errors: list[str],
    warnings: list[str],
) -> None:
    raw = (data.get(key) or "").strip()
    if not raw:
        warnings.append(f"`{key}` lipsă în {file_label}; se folosește defaultul sigur `{default}`.")
        return
    parsed = parse_numeric(raw, integer=integer)
    if parsed is None:
        errors.append(f"`{key}` din {file_label} trebuie să fie un număr valid (fără a afișa valoarea).")
        return
    if parsed < minimum:
        errors.append(f"`{key}` din {file_label} trebuie să fie >= `{minimum}`.")
        return
    if maximum_warning is not None and parsed > maximum_warning:
        warnings.append(
            f"`{key}` din {file_label} depășește `{maximum_warning}`: "
            "modelele gratuite Groq au fereastră de context limitată."
        )


def run_config_checks(
    main_env_path: Path | str = MAIN_ENV,
    groq_env_path: Path | str = GROQ_ENV,
    role_file_path: Path | str = ROLE_FILE,
) -> tuple[bool, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    main_env = Path(main_env_path)
    groq_env = Path(groq_env_path)
    role_file = Path(role_file_path)

    if not main_env.exists():
        errors.append("Lipsește fișierul `.env`.")
    else:
        env_data = read_env_values(main_env)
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

        _check_limit(
            env_data,
            "COOLDOWN_SECONDS",
            "`.env`",
            default=DEFAULT_COOLDOWN_SECONDS,
            minimum=MIN_COOLDOWN_SECONDS,
            maximum_warning=WARN_COOLDOWN_SECONDS,
            errors=errors,
            warnings=warnings,
        )

    if not groq_env.exists():
        errors.append("Lipsește fișierul `providers/groq.env`.")
    else:
        groq_data = read_env_values(groq_env)
        if not (groq_data.get("GROQ_API_KEY") or "").strip():
            errors.append("Ai uitat să adaugi `GROQ_API_KEY` în `providers/groq.env`.")

        _check_limit(
            groq_data,
            "MAX_INPUT_CHARS",
            "`providers/groq.env`",
            default=DEFAULT_MAX_INPUT_CHARS,
            minimum=MIN_MAX_INPUT_CHARS,
            maximum_warning=WARN_MAX_INPUT_CHARS,
            integer=True,
            errors=errors,
            warnings=warnings,
        )
        _check_limit(
            groq_data,
            "TIMEOUT_SECONDS",
            "`providers/groq.env`",
            default=DEFAULT_TIMEOUT_SECONDS,
            minimum=MIN_TIMEOUT_SECONDS,
            maximum_warning=WARN_TIMEOUT_SECONDS,
            errors=errors,
            warnings=warnings,
        )

    if not role_file.exists() or not role_file.read_text(encoding="utf-8").strip():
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
fi

# 9. Generare șablon și fișier systemd
SERVICE_TEMPLATE="$PROJECT_DIR/deploy/discord-local-dispecer.service.example"
SERVICE_FILE="$PROJECT_DIR/deploy/${SERVICE_NAME}.service"

cat << 'INNER' > "$SERVICE_TEMPLATE"
[Unit]
Description=Discord Bridge (__SERVICE_NAME__)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=__USER__
WorkingDirectory=__PROJECT_PATH__
Environment="PATH=__UV_DIR__:/usr/local/bin:/usr/bin:/bin"
Environment="UV_CACHE_DIR=__PROJECT_PATH__/.uv-cache"
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=true
ReadWritePaths=__PROJECT_PATH__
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

# 11. Pre-sincronizare dependențe uv și verificare automată
echo "🐍 Pregătire mediu Python..."
"$UV_BIN" sync --script "$PROJECT_DIR/tests/check_config.py" 2>&1 | redact_stream
"$UV_BIN" sync --script "$PROJECT_DIR/discord-agent.py" 2>&1 | redact_stream
"$UV_BIN" sync --script "$PROJECT_DIR/providers/groq.py" 2>&1 | redact_stream

echo ""
echo "🔍 Verificare configurare:"
if [ "$INTERACTIVE" -eq 1 ]; then
    if ! "$UV_BIN" run "$PROJECT_DIR/tests/check_config.py" 2>&1 | redact_stream; then
        echo "❌ Configurarea nu e completă. Rulează din nou ./install.sh sau completează manual variabilele marcate." >&2
        exit 1
    fi
else
    "$UV_BIN" run "$PROJECT_DIR/tests/check_config.py" 2>&1 | redact_stream || true
fi

if compgen -G "$PROJECT_DIR/tests/test_*.py" >/dev/null 2>&1; then
    echo ""
    echo "🧪 Verificări de securitate (teste unitare):"
    # Testele exercită intenționat căi de eroare (HTTP 429/500, timeout); liniile de log
    # ale loggerilor nu sunt probleme de instalare, deci le ascundem, păstrând rezultatul
    # unittest și eventualele traceback-uri pe ecran.
    if ! (cd "$PROJECT_DIR" && "$UV_BIN" run python -m unittest discover -s tests -p 'test_*.py') 2>&1 \
        | redact_stream \
        | awk '!/(DEBUG|INFO|WARNING|ERROR|CRITICAL):[A-Za-z0-9_.]+:/'; then
        echo "❌ Testele de securitate au eșuat. Instalarea nu trebuie considerată validă." >&2
        exit 1
    fi
fi

echo "=================================================="
echo "✅ Instalare finalizată!"
if [ "$INTERACTIVE" -eq 1 ]; then
    echo "🚀 Instalare și pornire serviciu systemd (cere sudo)..."
    if sudo -v \
        && sudo cp "$SERVICE_FILE" "/etc/systemd/system/${SERVICE_NAME}.service" \
        && sudo systemctl daemon-reload \
        && sudo systemctl enable --now "$SERVICE_NAME"; then
        echo "✅ Serviciul $SERVICE_NAME este activat și pornit."
        echo "   Status:   sudo systemctl status $SERVICE_NAME"
        echo "   Loguri:   sudo journalctl -u $SERVICE_NAME -f"
    else
        echo "⚠️  Pornirea automată a eșuat (sunt necesare sudo / systemd)." >&2
        echo "   Rulează manual:" >&2
        echo "      sudo cp $SERVICE_FILE /etc/systemd/system/" >&2
        echo "      sudo systemctl daemon-reload && sudo systemctl enable --now $SERVICE_NAME" >&2
    fi
else
    echo "👉 Următorii pași:"
    echo "   1. Rulează ./install.sh într-un terminal real pentru configurare ghidată"
    echo "      (sau ./install.sh --renew pentru a re-intreba valorile; fără LLM/AI),"
    echo "      care instalează și pornește automat serviciul systemd."
    echo "   2. Validează: uv run tests/check_config.py"
    echo "   Sau activează manual:"
    echo "      sudo cp $SERVICE_FILE /etc/systemd/system/"
    echo "      sudo systemctl daemon-reload && sudo systemctl enable --now $SERVICE_NAME"
fi
echo "=================================================="
