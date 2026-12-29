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
_SECRET_OPENROUTER_API_KEY=""

cleanup_secrets() {
    unset _SECRET_DISCORD_TOKEN _SECRET_GROQ_API_KEY _SECRET_OPENROUTER_API_KEY
}
trap cleanup_secrets EXIT INT TERM

# Plasă de siguranță pentru output-ul comenzilor externe (curl, uv etc.).
# Pattern-urile statice sunt date la sed; valorile exacte ale secretelor sunt
# înlocuite DOAR în Bash, ca să nu ajungă niciodată în argv-ul unui proces copil.
redact_stream() {
    local static_expr='s/[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}/***[BLOCKED_CREDENTIAL]***/g; s/gsk_[A-Za-z0-9_-]{20,}/***[BLOCKED_CREDENTIAL]***/g; s/sk-or-v1-[A-Za-z0-9_-]{20,}/***[BLOCKED_CREDENTIAL]***/g; s/AGE-SECRET-KEY-[0-9A-Za-z-]+/***[BLOCKED_CREDENTIAL]***/g'
    local line=""
    sed -E "$static_expr" | while IFS= read -r line || [ -n "$line" ]; do
        if [ -n "${_SECRET_DISCORD_TOKEN:-}" ]; then
            line="${line//"$_SECRET_DISCORD_TOKEN"/***[BLOCKED_CREDENTIAL]***}"
        fi
        if [ -n "${_SECRET_GROQ_API_KEY:-}" ]; then
            line="${line//"$_SECRET_GROQ_API_KEY"/***[BLOCKED_CREDENTIAL]***}"
        fi
        if [ -n "${_SECRET_OPENROUTER_API_KEY:-}" ]; then
            line="${line//"$_SECRET_OPENROUTER_API_KEY"/***[BLOCKED_CREDENTIAL]***}"
        fi
        printf '%s\n' "$line"
    done
}

assert_secrets_untracked() {
    if git -C "$PROJECT_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        local f=""
        for f in .env providers/groq.env providers/openrouter.env; do
            if git -C "$PROJECT_DIR" ls-files --error-unmatch "$f" >/dev/null 2>&1; then
                echo "❌ REFUZ INSTALAREA: '$f' este urmărit de Git!" >&2
                echo "   Resetează imediat cheile și elimină fișierul din istoric înainte de a continua." >&2
                exit 1
            fi
        done
        # rol_agent.info (#207): rol personalizat local, nu trebuie să fie în indexul Git.
        if git -C "$PROJECT_DIR" ls-files --error-unmatch rol_agent.info >/dev/null 2>&1; then
            echo "❌ REFUZ INSTALAREA: 'rol_agent.info' este încă urmărit de Git." >&2
            echo "   Păstrează-ți rolul local și scoate-l din Git fără să ștergi fișierul:" >&2
            echo "   git rm --cached rol_agent.info" >&2
            exit 1
        fi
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
UPGRADE=0
while [ $# -gt 0 ]; do
    arg="$1"
    shift
    case "$arg" in
        --non-interactive)
            NON_INTERACTIVE=1
            ;;
        --renew|--reconfigure)
            FORCE_RENEW=1
            ;;
        --upgrade)
            UPGRADE=1
            ;;
        --yes)
            VERSION_YES=1
            ;;
        --version=*)
            VERSION_SWITCH=1
            VERSION_TARGET="${arg#--version=}"
            ;;
        --version|-version)
            VERSION_SWITCH=1
            # Acceptă și forma cu spațiu (--version vX.Y): consumă valoarea doar dacă nu e alt flag (#199).
            if [ $# -gt 0 ] && [[ "$1" != -* ]]; then
                VERSION_TARGET="$1"
                shift
            fi
            ;;
        --help|-h)
            echo "Utilizare: ./install.sh [--non-interactive | --renew | --upgrade | --version <vX.Y[.Z]|latest> [--yes]]"
            echo "  (implicit)         completează doar cheile goale, păstrează restul"
            echo "  --renew            reîntreabă toate valorile (inclusiv rolul agentului); ENTER = păstrează cea veche"
            echo "                     (alias: --reconfigure; necesită terminal real / TTY)"
            echo "  --upgrade          upgrade: păstrează toate cheile, adaugă fișierele lipsă"
            echo "                     și întreabă doar OPENROUTER_API_KEY (necesită TTY)."
            echo "                     NU face git pull (nu aduce cod nou de pe GitHub); pentru cod nou:"
            echo "                     rulează mai întâi git switch main && git pull --ff-only"
            echo "  --non-interactive  nu cere secrete, generează doar structura și șabloanele"
            echo "  --version          schimbă versiunea bootstrap-ului (clean slate, distructiv)"
            echo "                     necesită TTY real sau --yes; incompatibil cu --renew / --upgrade;"
            echo "                     cu --non-interactive e permis doar împreună cu --yes"
            echo "  --yes              confirmă automat operațiunile distructive (fără prompt interactiv)"
            exit 0
            ;;
        *)
            echo "❌ Opțiune necunoscută: $arg" >&2
            exit 2
            ;;
    esac
done

if [ "$NON_INTERACTIVE" -eq 1 ] && { [ "$FORCE_RENEW" -eq 1 ] || [ "$UPGRADE" -eq 1 ]; }; then
    echo "❌ --renew / --upgrade și --non-interactive nu pot fi folosite împreună." >&2
    exit 2
fi

if [ "$UPGRADE" -eq 1 ] && [ "$FORCE_RENEW" -eq 1 ]; then
    echo "❌ --upgrade și --renew nu pot fi folosite împreună." >&2
    exit 2
fi

if [ "$VERSION_SWITCH" -eq 1 ] && { [ "$FORCE_RENEW" -eq 1 ] || [ "$UPGRADE" -eq 1 ]; }; then
    echo "❌ --version (clean slate) este incompatibil cu --renew / --upgrade (inclusiv cu --yes)." >&2
    exit 2
fi

if [ "$VERSION_SWITCH" -eq 1 ] && [ "$NON_INTERACTIVE" -eq 1 ] && [ "$VERSION_YES" -eq 0 ]; then
    echo "❌ --version este incompatibil cu --non-interactive fără --yes." >&2
    exit 2
fi

if [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ] && [ -t 1 ] && [ "${TERM:-dumb}" != "dumb" ]; then
    INTERACTIVE=1
fi

if [ "$FORCE_RENEW" -eq 1 ] && [ "$INTERACTIVE" -ne 1 ]; then
    echo "❌ --renew necesită un terminal real (TTY), pentru a nu expune secrete către un agent/LLM/CI." >&2
    exit 1
fi

if [ "$UPGRADE" -eq 1 ] && [ "$INTERACTIVE" -ne 1 ]; then
    echo "❌ --upgrade necesită un terminal real (TTY), pentru a nu expune secrete către un agent/LLM/CI." >&2
    exit 1
fi

if [ "$VERSION_SWITCH" -eq 1 ] && [ "$INTERACTIVE" -ne 1 ] && [ "$VERSION_YES" -eq 0 ]; then
    echo "❌ --version necesită un terminal real (TTY) sau --yes, pentru a nu expune secrete către un agent/LLM/CI." >&2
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
            OPENROUTER_API_KEY) _SECRET_OPENROUTER_API_KEY="$value" ;;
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
        if [ "$numeric" = "1" ] && { [[ ! "$value" =~ ^[0-9]+$ ]] || [ "$value" = "0" ]; }; then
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
# Versiunea vine din pyproject.toml (sursa unică de adevăr, ca la !version #202); fără literal hardcodat (#209).
INSTALLER_VERSION=""
if [ -f "$PROJECT_DIR/pyproject.toml" ]; then
    INSTALLER_VERSION="$(sed -n 's/^version = "\([^"]*\)".*/\1/p' "$PROJECT_DIR/pyproject.toml" | head -n 1)"
fi
if [ -n "$INSTALLER_VERSION" ]; then
    echo "🏗️  Discord Bridge — Installer v$INSTALLER_VERSION"
else
    echo "🏗️  Discord Bridge — Installer"
fi
unset INSTALLER_VERSION
echo "📁 Director: $PROJECT_DIR"
echo "👤 Utilizator: $CURRENT_USER"
echo "=================================================="

assert_secrets_untracked

# ── Selector de versiune (clean slate, distructiv) ─────────────────────────────
switch_version() {
    local target="$1"
    local src_base="https://codeload.github.com/peviitor-ro/discord-local-dispecer/tar.gz/refs/tags"
    local src_main="https://codeload.github.com/peviitor-ro/discord-local-dispecer/tar.gz/refs/heads/main"
    local ref="" tag_files="install.sh README.md LICENSE" f="" tmpdir="" tree="" local_tag=0

    # Resolvează versiunea: tag local → git archive; altfel GitHub; latest → main (bootstrap)
    if git -C "$PROJECT_DIR" rev-parse --verify --quiet "refs/tags/$target" >/dev/null 2>&1; then
        local_tag=1
        ref="$target"
    elif [ "$target" = "latest" ]; then
        ref="main"
    elif [[ "$target" =~ ^v[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
        # Tag publicat pe GitHub (ex. v0.1, v0.0.3): descărcat din codeload.
        ref="$target"
    else
        echo "❌ Versiune necunoscută: '$target'. Folosește un tag vX.Y[.Z] (ex. v0.1) sau latest." >&2
        return 1
    fi

    if [ "$VERSION_YES" -eq 0 ] && [ "$INTERACTIVE" -eq 1 ]; then
        echo ""
        echo "⚠️  Se șterg TOATE fișierele locale, inclusiv .env și providers/groq.env."
        echo "    Sursa: arborele complet din $ref. Nu se păstrează nimic din configurarea veche."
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
        # latest: arborele complet de pe main (altfel installerul nu are codul sursă, #131)
        curl -LsSf "$src_main" -o "$tmpdir/src.tar.gz" || {
            echo "❌ Nu pot descărca arborele main." >&2
            rm -rf "$tmpdir"
            return 1
        }
        tar -xzf "$tmpdir/src.tar.gz" -C "$tree" --strip-components=1 || {
            echo "❌ Nu pot extrage arhiva main." >&2
            rm -rf "$tmpdir"
            return 1
        }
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
    # Păstrează modul non-interactiv cerut explicit (#185); nu propaga --version (buclă) sau --yes.
    if [ "$NON_INTERACTIVE" -eq 1 ]; then
        echo "🔄 Rulare automată non-interactivă a installerului acestei versiuni..."
        exec bash "$PROJECT_DIR/install.sh" --non-interactive
    fi
    echo "🔄 Rulare automată a installerului acestei versiuni..."
    exec bash "$PROJECT_DIR/install.sh"
}

if [ "$VERSION_SWITCH" -eq 1 ]; then
    if [ -z "$VERSION_TARGET" ]; then
        echo "❌ --version necesită o valoare: vX.Y[.Z] (ex. v0.1) | latest" >&2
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

# 1b. Antigravity CLI (agy) — fallback final pentru task-uri GitHub (#109)
AGY_INSTALL_URL="https://antigravity.google/cli/install.sh"
ensure_agy() {
    export PATH="$HOME/.local/bin:$PATH"
    if command -v agy >/dev/null 2>&1; then
        echo "✅ agy (Antigravity CLI) este deja instalat."
        return 0
    fi
    if [ "$NON_INTERACTIVE" -eq 1 ]; then
        echo "⏭️  agy lipsă; instalarea automată e sărită în modul --non-interactive."
        echo "   Instalează manual: curl -fsSL $AGY_INSTALL_URL | bash"
        return 0
    fi
    echo "🤖 Instalare Antigravity CLI (agy) în $HOME/.local/bin..."
    local agy_script=""
    if ! agy_script="$(curl -fsSL "$AGY_INSTALL_URL" 2>&1 | redact_stream)"; then
        echo "⚠️  Nu s-a putut descărca installerul agy; Discord Bridge continuă fără el." >&2
        echo "   Retry manual: curl -fsSL $AGY_INSTALL_URL | bash" >&2
        unset agy_script
        return 0
    fi
    if printf '%s\n' "$agy_script" | bash 2>&1 | redact_stream; then
        export PATH="$HOME/.local/bin:$PATH"
        if command -v agy >/dev/null 2>&1; then
            echo "✅ agy instalat în $HOME/.local/bin."
            echo "   Pașii de autentificare sunt afișați la finalul instalării."
        else
            echo "⚠️  Instalatorul agy a terminat, dar 'agy' nu e în PATH." >&2
            echo "   Adaugă \"\$HOME/.local/bin\" în PATH și verifică: command -v agy" >&2
        fi
    else
        echo "⚠️  Instalarea agy a eșuat; Discord Bridge continuă fără el." >&2
        echo "   Retry manual: curl -fsSL $AGY_INSTALL_URL | bash" >&2
    fi
    unset agy_script
}
ensure_agy

# 1c. Agenți de codare CLI (OpenCode + Kilo), binar standalone, fără Node.js (#104)
OPENCODE_INSTALL_URL="https://opencode.ai/v2/install"
KILO_INSTALL_URL="https://kilo.ai/cli/install"
OPENCODE_CONFIG="$HOME/.config/opencode/opencode.jsonc"

ensure_coding_cli() {
    local name="$1" url="$2" bin="$3" bin_dir="$4" version="" script=""
    if command -v "$bin" >/dev/null 2>&1 || [ -x "$bin_dir/$bin" ]; then
        export PATH="$bin_dir:$PATH"
        version="$("$bin" --version 2>/dev/null || true)"
        version="${version%%$'\n'*}"
        if [ -n "$version" ]; then
            echo "✅ $bin este deja instalat ($version)."
        else
            echo "✅ $bin este deja instalat."
        fi
        return 0
    fi
    if [ "$NON_INTERACTIVE" -eq 1 ]; then
        echo "⏭️  $bin lipsă; instalarea automată e sărită în modul --non-interactive."
        echo "   Instalează manual: curl -fsSL $url | bash"
        return 0
    fi
    if ! command -v tar >/dev/null 2>&1; then
        echo "⚠️  'tar' lipsește; nu pot instala $name. Manual: curl -fsSL $url | bash" >&2
        return 0
    fi
    echo "📦 Instalare $name ($url)..."
    if ! script="$(curl -fsSL "$url" 2>&1 | redact_stream)"; then
        echo "⚠️  Nu s-a putut descărca installerul $name; Discord Bridge continuă fără el." >&2
        echo "   Manual: curl -fsSL $url | bash" >&2
        unset script
        return 0
    fi
    if printf '%s\n' "$script" | bash 2>&1 | redact_stream; then
        export PATH="$bin_dir:$PATH"
        if command -v "$bin" >/dev/null 2>&1; then
            echo "✅ $bin instalat."
        else
            echo "⚠️  Instalatorul $name a terminat, dar '$bin' nu e în PATH." >&2
        fi
    else
        echo "⚠️  Instalarea $name a eșuat; Discord Bridge continuă fără el." >&2
        echo "   Manual: curl -fsSL $url | bash" >&2
    fi
    unset script
}

ensure_opencode() {
    ensure_coding_cli "OpenCode CLI" "$OPENCODE_INSTALL_URL" opencode "$HOME/.opencode/bin"
    if command -v opencode >/dev/null 2>&1 && { [ ! -f "$OPENCODE_CONFIG" ] || ! grep -q '"model"' "$OPENCODE_CONFIG"; }; then
        umask 077
        mkdir -p "$(dirname "$OPENCODE_CONFIG")"
        cat > "$OPENCODE_CONFIG" << 'INNER'
{
  "$schema": "https://opencode.ai/config.json",
  "model": "opencode/big-pickle"
}
INNER
        chmod 600 "$OPENCODE_CONFIG"
        echo "✅ Model implicit OpenCode configurat: opencode/big-pickle."
    fi
}

ensure_kilo() {
    ensure_coding_cli "Kilo CLI" "$KILO_INSTALL_URL" kilo "$HOME/.kilo/bin"
}

ensure_opencode
ensure_kilo

# 1d. age + age-keygen — transfer securizat de mesaje/credentiale (#117)
AGE_VERSION="1.4.0"
AGE_MANUAL_URL="https://age-encryption.org/install"
ensure_age() {
    export PATH="$HOME/.local/bin:$PATH"
    if command -v age >/dev/null 2>&1 && command -v age-keygen >/dev/null 2>&1; then
        echo "✅ age + age-keygen sunt deja instalate ($(age --version 2>/dev/null | head -n 1 || true))."
        return 0
    fi
    if [ "$NON_INTERACTIVE" -eq 1 ]; then
        echo "⏭️  age/age-keygen lipsă; instalarea automată e sărită în modul --non-interactive."
        echo "   Instalează manual: $AGE_MANUAL_URL"
        return 0
    fi
    (
        local os="" arch="" url="" expected="" tmp="" tmpdir="" check_cmd=""
        os="$(uname -s | tr '[:upper:]' '[:lower:]')"
        arch="$(uname -m)"
        case "$os" in linux) os="linux" ;; darwin) os="darwin" ;; *) os="" ;; esac
        case "$arch" in x86_64|amd64) arch="amd64" ;; aarch64|arm64) arch="arm64" ;; *) arch="" ;; esac
        if [ -z "$os" ] || [ -z "$arch" ]; then
            echo "⚠️  Arhitectură nesuportată pentru auto-instalarea age ($(uname -s)/$(uname -m)); Discord Bridge continuă fără el." >&2
            echo "   Manual: $AGE_MANUAL_URL" >&2
            return 0
        fi
        case "${os}/${arch}" in
            linux/arm64) expected="2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436" ;;
            linux/amd64) expected="63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd" ;;
            darwin/arm64) expected="4df1e454ac5385da12332df159e74c1c834cd59aac80dc084d0dcac3a9ce4876" ;;
            darwin/amd64) expected="1e85787809b37cd1917f67029f47f47ee9c9940545beb1f60e08ee5feac3fade" ;;
        esac
        url="https://dl.filippo.io/age/v${AGE_VERSION}?for=${os}/${arch}"
        tmp="$(mktemp)"
        tmpdir="$(mktemp -d)"
        trap 'rm -rf "$tmp" "$tmpdir"' EXIT

        echo "📦 Instalare age v${AGE_VERSION} (${os}/${arch}) în $HOME/.local/bin..."
        if ! curl -fsSL "$url" -o "$tmp" 2>&1 | redact_stream; then
            echo "⚠️  Nu s-a putut descărca age v${AGE_VERSION}; Discord Bridge continuă fără el." >&2
            echo "   Retry manual: $AGE_MANUAL_URL" >&2
            return 0
        fi
        if command -v sha256sum >/dev/null 2>&1; then
            check_cmd="sha256sum -c"
        elif command -v shasum >/dev/null 2>&1; then
            check_cmd="shasum -a 256 -c"
        else
            echo "⚠️  Lipsesc sha256sum/shasum; nu pot verifica integritatea age; instalare anulată." >&2
            echo "   Manual: $AGE_MANUAL_URL" >&2
            return 0
        fi
        if ! printf '%s  %s\n' "$expected" "$tmp" | $check_cmd - >/dev/null 2>&1; then
            echo "⚠️  Verificarea SHA256 pentru age a eșuat; instalare anulată." >&2
            echo "   Manual: $AGE_MANUAL_URL" >&2
            return 0
        fi
        if ! tar -xzf "$tmp" -C "$tmpdir" 2>&1 | redact_stream; then
            echo "⚠️  Nu s-a putut extrage arhiva age; Discord Bridge continuă fără el." >&2
            echo "   Manual: $AGE_MANUAL_URL" >&2
            return 0
        fi
        if ! mkdir -p "$HOME/.local/bin"; then
            echo "⚠️  Nu s-a putut crea $HOME/.local/bin; Discord Bridge continuă fără age." >&2
            echo "   Manual: $AGE_MANUAL_URL" >&2
            return 0
        fi
        if ! install -m 755 "$tmpdir/age/age" "$HOME/.local/bin/age" \
            || ! install -m 755 "$tmpdir/age/age-keygen" "$HOME/.local/bin/age-keygen"; then
            echo "⚠️  Nu s-a putut instala age în $HOME/.local/bin; Discord Bridge continuă fără el." >&2
            echo "   Manual: $AGE_MANUAL_URL" >&2
            return 0
        fi
        echo "✅ age + age-keygen v${AGE_VERSION} instalate în $HOME/.local/bin."
    )
}
ensure_age

# 2. Creare arhitectură de foldere
echo "📂 Creare structură de directoare..."
mkdir -p "$PROJECT_DIR"/{commands,providers,security,tests,deploy}

# 3. Generare .gitignore (nu suprascrie dacă există)
if [ ! -f "$PROJECT_DIR/.gitignore" ]; then
cat << 'INNER' > "$PROJECT_DIR/.gitignore"
.env
*.env
rol_agent.info
*.service
!*.env.example
!*.service.example
__pycache__/
*.py[cod]
workspace/
.uv-cache/
.venv/
.opencode-cache/
.opencode-data/
.age/
uv.lock
INNER
fi
# .gitignore existent nu se suprascrie, dar instalările vechi trebuie să ignore rol_agent.info (#207).
if ! grep -qxF 'rol_agent.info' "$PROJECT_DIR/.gitignore" 2>/dev/null; then
    printf 'rol_agent.info\n' >> "$PROJECT_DIR/.gitignore"
fi

# 4. Generare șabloane .example (fără valori reale; sursa de adevăr e în repo)
if [ ! -f "$PROJECT_DIR/.env.example" ]; then
    echo "❌ Lipsește .env.example în $PROJECT_DIR" >&2
    exit 1
fi

if [ ! -f "$PROJECT_DIR/providers/groq.env.example" ]; then
    echo "❌ Lipsește providers/groq.env.example în $PROJECT_DIR" >&2
    exit 1
fi

if [ ! -f "$PROJECT_DIR/providers/openrouter.env.example" ]; then
    echo "❌ Lipsește providers/openrouter.env.example în $PROJECT_DIR" >&2
    exit 1
fi

OPENROUTER_ENV_FILE="$PROJECT_DIR/providers/openrouter.env"

# 5. Generare fișiere locale .env (fără a suprascrie dacă există deja)
FRESH_INSTALL=0
[ -f "$MAIN_ENV_FILE" ] || FRESH_INSTALL=1
[ -f "$MAIN_ENV_FILE" ] || cp "$PROJECT_DIR/.env.example" "$MAIN_ENV_FILE"
[ -f "$GROQ_ENV_FILE" ] || cp "$PROJECT_DIR/providers/groq.env.example" "$GROQ_ENV_FILE"
[ -f "$OPENROUTER_ENV_FILE" ] || cp "$PROJECT_DIR/providers/openrouter.env.example" "$OPENROUTER_ENV_FILE"
chmod 600 "$MAIN_ENV_FILE" "$GROQ_ENV_FILE" "$OPENROUTER_ENV_FILE"

# 5a. Generare rol_agent.info (dacă lipsește sau e gol); nu suprascrie o instalare existentă
ROLE_PROMPT_NEEDED=0
if [ ! -s "$PROJECT_DIR/rol_agent.info" ]; then
    ROLE_PROMPT_NEEDED=1
cat << 'INNER' > "$PROJECT_DIR/rol_agent.info"
Ești un asistent tehnic senior și dispecer de dezvoltare care rulează pe un Raspberry Pi.
Răspunde scurt, clar, la obiect și în limba română.
INNER
fi
# Mod privat (600) chiar și pe rol existent din instalările vechi (#207); conținutul nu se suprascrie.
chmod 600 "$PROJECT_DIR/rol_agent.info"

# 5b. Configurare ghidată (doar în TTY real; niciodată prin agent/LLM/CI)
if [ "$INTERACTIVE" -eq 1 ]; then
    echo ""
    if [ "$UPGRADE" -eq 1 ]; then
        echo "⬆️  Upgrade: păstrez toate cheile existente; întreb doar OPENROUTER_API_KEY."
        echo "   ⚠️  NU lipi cheia în chat, GitHub Issue sau către vreun LLM/AI."
        prompt_secret "OPENROUTER_API_KEY" "$OPENROUTER_ENV_FILE" \
            "1) OPENROUTER_API_KEY — https://openrouter.ai/keys → Create API Key (ENTER = sari / păstrezi)."
    else
        if [ "$FORCE_RENEW" -eq 1 ]; then
            echo "🔧 Re-configurare ghidată (--renew): ENTER la orice pas păstrează valoarea veche."
        else
            echo "🔧 Configurare ghidată:"
        fi
        echo "   ⚠️  NU lipi aceste valori în chat, GitHub Issue sau către vreun LLM/AI."
        echo "   ⚠️  Dacă le-ai partajat deja, resetează-le imediat (Developer Portal / Groq Console / OpenRouter)."

        prompt_secret "DISCORD_TOKEN" "$MAIN_ENV_FILE" \
            "1) DISCORD_TOKEN — Discord Developer Portal → Application → Bot → Reset Token."

        prompt_value "DISCORD_CHANNEL_ID" "$MAIN_ENV_FILE" "" \
            "2) DISCORD_CHANNEL_ID — Discord: Settings → Advanced → Developer Mode ON → right-click pe canal → Copy Channel ID." "1"

        prompt_value "DISCORD_USER_ID" "$MAIN_ENV_FILE" "" \
            "3) DISCORD_USER_ID — cu Developer Mode ON → right-click pe propriul avatar → Copy User ID." "1"

        prompt_secret "GROQ_API_KEY" "$GROQ_ENV_FILE" \
            "4) GROQ_API_KEY — https://console.groq.com/keys → Create API Key."

        prompt_secret "OPENROUTER_API_KEY" "$OPENROUTER_ENV_FILE" \
            "5) OPENROUTER_API_KEY — https://openrouter.ai/keys → Create API Key (ENTER = sari; fallback la Groq)."

        prompt_value "COOLDOWN_SECONDS" "$MAIN_ENV_FILE" "2" \
            "6) COOLDOWN_SECONDS — interval minim între mesaje (anti-spam), implicit 2 secunde." "1"

        # Rolul agentului: la instalare sau --renew; ENTER păstrează defaultul / rolul curent.
        if [ "$FORCE_RENEW" -eq 1 ] || [ "$FRESH_INSTALL" -eq 1 ] || [ "$ROLE_PROMPT_NEEDED" -eq 1 ]; then
            printf '\n%s\n' "7) Rolul agentului (rol_agent.info) — system prompt folosit la fiecare răspuns și afișat de !help."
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

# Modulele security/ și providers/*.py sunt sursa de adevăr din repo.
# install.sh nu le suprascrie; verificăm doar prezența pe instalări incomplete.
for required in discord-agent.py security/config.py security/env.py security/allowlist.py security/redaction.py security/resource_guards.py providers/groq.py providers/base.py providers/openrouter.py providers/fallback.py commands/dispatch.py commands/__init__.py commands/registry.py commands/help.py commands/check.py commands/task.py commands/github.py commands/update_llms.py commands/version.py tools/__init__.py tools/github.py tools/age.py; do
    if [ ! -f "$PROJECT_DIR/$required" ]; then
        echo "⚠️  Lipsă: $required (repo incomplet). Re-clonează repository-ul sau restaurează fișierul."
    fi
done

# 8. Validatorul configurare vine din repo (tests/check_config.py); nu se regenerează aici.
if [ ! -f "$PROJECT_DIR/tests/check_config.py" ]; then
    echo "❌ Lipsește tests/check_config.py în $PROJECT_DIR" >&2
    exit 1
fi

# 9. Generare șablon și fișier systemd
SERVICE_TEMPLATE="$PROJECT_DIR/deploy/discord-local-dispecer.service.example"
SERVICE_FILE="$PROJECT_DIR/deploy/${SERVICE_NAME}.service"

if [ ! -f "$SERVICE_TEMPLATE" ]; then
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
fi

sed -e "s|__SERVICE_NAME__|$SERVICE_NAME|g" \
    -e "s|__USER__|$CURRENT_USER|g" \
    -e "s|__PROJECT_PATH__|$PROJECT_DIR|g" \
    -e "s|__UV_DIR__|$UV_DIR|g" \
    -e "s|__UV_BIN__|$UV_BIN|g" \
    "$SERVICE_TEMPLATE" > "$SERVICE_FILE"
# Unit-ul systemd nu conține secrete: repară umask 077 global (0600/0700) (#208).
chmod 755 "$PROJECT_DIR/deploy"
chmod 644 "$SERVICE_FILE"

# 11. Pre-sincronizare dependențe uv și verificare automată
echo "🐍 Pregătire mediu Python..."
"$UV_BIN" sync --script "$PROJECT_DIR/tests/check_config.py" 2>&1 | redact_stream
"$UV_BIN" sync --script "$PROJECT_DIR/discord-agent.py" 2>&1 | redact_stream
"$UV_BIN" sync --script "$PROJECT_DIR/providers/groq.py" 2>&1 | redact_stream
"$UV_BIN" sync --script "$PROJECT_DIR/providers/openrouter.py" 2>&1 | redact_stream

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
        && sudo install -m 644 "$SERVICE_FILE" "/etc/systemd/system/${SERVICE_NAME}.service" \
        && sudo systemctl daemon-reload \
        && sudo systemctl enable --now "$SERVICE_NAME" \
        && sudo systemctl restart "$SERVICE_NAME"; then
        # #210: --upgrade nu descarcă cod din Git; spunem exact cu ce fișiere (și ce commit) am repornit.
        if [ "$UPGRADE" -eq 1 ]; then
            echo "✅ Serviciul $SERVICE_NAME a fost repornit cu fișierele din folderul curent."
        else
            echo "✅ Serviciul $SERVICE_NAME este activat, pornit cu fișierele din folderul curent."
        fi
        if git -C "$PROJECT_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
            GIT_BRANCH="$(git -C "$PROJECT_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "necunoscut")"
            [ "$GIT_BRANCH" != "HEAD" ] || GIT_BRANCH="detached HEAD"
            GIT_COMMIT="$(git -C "$PROJECT_DIR" rev-parse --short HEAD 2>/dev/null || echo "necunoscut")"
            echo "   Git: branch $GIT_BRANCH · commit $GIT_COMMIT"
            unset GIT_BRANCH GIT_COMMIT
        fi
        if [ "$UPGRADE" -eq 1 ]; then
            echo "   ℹ️  --upgrade nu descarcă cod de pe GitHub și nu face git pull."
            echo "      Pentru ultimul cod: git switch main && git pull --ff-only, apoi ./install.sh --upgrade."
        fi
        echo "   Status:   sudo systemctl status $SERVICE_NAME"
        echo "   Loguri:   sudo journalctl -u $SERVICE_NAME -f"
    else
        echo "⚠️  Pornirea automată a eșuat (sunt necesare sudo / systemd)." >&2
        echo "   Rulează manual:" >&2
        echo "      sudo install -m 644 $SERVICE_FILE /etc/systemd/system/" >&2
        echo "      sudo systemctl daemon-reload && sudo systemctl enable --now $SERVICE_NAME" >&2
        echo "      sudo systemctl restart $SERVICE_NAME" >&2
    fi
else
    echo "👉 Următorii pași:"
    echo "   1. Rulează ./install.sh într-un terminal real pentru configurare ghidată"
    echo "      (sau ./install.sh --renew / --upgrade pentru a re-intreba valorile; fără LLM/AI),"
    echo "      care instalează și pornește automat serviciul systemd."
    echo "      Notă: --upgrade NU face git pull. Pentru cod nou de pe GitHub, rulează înainte:"
    echo "      git switch main && git pull --ff-only, apoi ./install.sh --upgrade"
    echo "   2. Validează: uv run tests/check_config.py"
    echo "   Sau activează manual:"
    echo "      sudo install -m 644 $SERVICE_FILE /etc/systemd/system/"
    echo "      sudo systemctl daemon-reload && sudo systemctl enable --now $SERVICE_NAME"
fi
echo "=================================================="
echo ""
echo "🔐 Autentificare Antigravity CLI (agy) + GitHub — într-un terminal nou, separat:"
echo "   1. agy --version         → verifică instalarea"
echo "   2. agy login             → deschide browserul pentru login Google (contul Antigravity)"
echo "      (dacă ești pe SSH fără browser: agy login --no-browser, apoi introdu codul din browser)"
echo "   3. agy login --status    → confirmă că ești autentificat"
echo "   4. gh auth login         → GitHub device flow (browser), pentru operațiuni repo / PR"
echo "   (install.sh nu automatizează login-ul; agy e fallback-ul OpenCode → Kilo → agy)"
