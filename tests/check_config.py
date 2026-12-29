# /// script
# requires-python = ">=3.11"
# ///

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from security.config import (  # noqa: E402
    ALLOWED_TASK_PROVIDERS,
    DEFAULT_COOLDOWN_SECONDS,
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_TIMEOUT_SECONDS,
    MIN_COOLDOWN_SECONDS,
    MIN_MAX_INPUT_CHARS,
    MIN_MAX_OUTPUT_TOKENS,
    MIN_TIMEOUT_SECONDS,
    WARN_COOLDOWN_SECONDS,
    WARN_MAX_INPUT_CHARS,
    WARN_MAX_OUTPUT_TOKENS,
    WARN_TIMEOUT_SECONDS,
    parse_numeric,
)
from security.env import read_env_values  # noqa: E402

MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = ROOT_DIR / "providers" / "groq.env"
OPENROUTER_ENV = ROOT_DIR / "providers" / "openrouter.env"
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
            "modelele gratuite pot avea fereastră de context limitată."
        )


def _check_provider_env(
    *,
    label: str,
    key_name: str,
    path: Path,
    errors: list[str],
    warnings: list[str],
) -> bool:
    """Validează un fișier provider; returnează True dacă are cheia setată."""
    if not path.exists():
        # Fișierul providerului e opțional când alt provider e configurat.
        return False
    data = read_env_values(path)
    configured = bool((data.get(key_name) or "").strip())
    if not configured:
        warnings.append(f"`{key_name}` lipsește în `{label}` (providerul va fi sărit la fallback).")
    _check_limit(
        data,
        "MAX_INPUT_CHARS",
        f"`{label}`",
        default=DEFAULT_MAX_INPUT_CHARS,
        minimum=MIN_MAX_INPUT_CHARS,
        maximum_warning=WARN_MAX_INPUT_CHARS,
        integer=True,
        errors=errors,
        warnings=warnings,
    )
    _check_limit(
        data,
        "MAX_OUTPUT_TOKENS",
        f"`{label}`",
        default=DEFAULT_MAX_OUTPUT_TOKENS,
        minimum=MIN_MAX_OUTPUT_TOKENS,
        maximum_warning=WARN_MAX_OUTPUT_TOKENS,
        integer=True,
        errors=errors,
        warnings=warnings,
    )
    _check_limit(
        data,
        "TIMEOUT_SECONDS",
        f"`{label}`",
        default=DEFAULT_TIMEOUT_SECONDS,
        minimum=MIN_TIMEOUT_SECONDS,
        maximum_warning=WARN_TIMEOUT_SECONDS,
        errors=errors,
        warnings=warnings,
    )
    return configured


def run_config_checks(
    main_env_path: Path | str = MAIN_ENV,
    groq_env_path: Path | str = GROQ_ENV,
    role_file_path: Path | str = ROLE_FILE,
    openrouter_env_path: Path | str = OPENROUTER_ENV,
) -> tuple[bool, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    main_env = Path(main_env_path)
    groq_env = Path(groq_env_path)
    openrouter_env = Path(openrouter_env_path)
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
        elif not (channel_id.isascii() and channel_id.isdigit() and int(channel_id) > 0):
            errors.append("`DISCORD_CHANNEL_ID` trebuie să fie un ID numeric valid (doar cifre).")

        user_id = (env_data.get("DISCORD_USER_ID") or "").strip()
        if not user_id:
            errors.append("Ai uitat să adaugi `DISCORD_USER_ID` în `.env`.")
        elif not (user_id.isascii() and user_id.isdigit() and int(user_id) > 0):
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

        # #110: TASK_PROVIDERS e opțional; numele necunoscute sunt ignorate (fără a afișa valoarea).
        raw_providers = (env_data.get("TASK_PROVIDERS") or "").strip()
        if raw_providers:
            unknown = [
                name.strip().lower()
                for name in raw_providers.split(",")
                if name.strip().lower() not in ALLOWED_TASK_PROVIDERS
            ]
            if unknown:
                warnings.append(
                    "`TASK_PROVIDERS` conține provideri necunoscuți (ignorați); "
                    f"valizi: {', '.join(ALLOWED_TASK_PROVIDERS)}."
                )

    groq_ok = _check_provider_env(
        label="providers/groq.env",
        key_name="GROQ_API_KEY",
        path=groq_env,
        errors=errors,
        warnings=warnings,
    )
    openrouter_ok = _check_provider_env(
        label="providers/openrouter.env",
        key_name="OPENROUTER_API_KEY",
        path=openrouter_env,
        errors=errors,
        warnings=warnings,
    )

    # Cel puțin un provider trebuie configurat (upgrade v0.0.2 păstrează Groq).
    if not groq_ok and not openrouter_ok:
        errors.append(
            "Configurează cel puțin un provider LLM: `GROQ_API_KEY` în `providers/groq.env` "
            "sau `OPENROUTER_API_KEY` în `providers/openrouter.env`."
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
