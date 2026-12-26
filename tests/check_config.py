# /// script
# requires-python = ">=3.11"
# ///

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from security.env import read_env_values  # noqa: E402

MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = ROOT_DIR / "providers" / "groq.env"
ROLE_FILE = ROOT_DIR / "rol_agent.info"

DEFAULT_COOLDOWN_SECONDS = 2
DEFAULT_MAX_INPUT_CHARS = 8000
DEFAULT_TIMEOUT_SECONDS = 25
FREE_MODEL_MAX_INPUT_CHARS = 8000


def _parse_numeric(raw: str | None, *, integer: bool = False) -> float | int | None:
    """Parsează o valoare numerică ASCII, fără a o afișa în mesaje."""
    value = (raw or "").strip()
    if not value or not value.isascii():
        return None
    try:
        return int(value) if integer else float(value)
    except ValueError:
        return None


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
    parsed = _parse_numeric(raw, integer=integer)
    if parsed is None:
        errors.append(f"`{key}` din {file_label} trebuie să fie un număr valid (fără a afișa valoarea).")
        return
    if parsed < minimum or parsed != parsed or parsed in (float("inf"), float("-inf")):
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
            minimum=0,
            maximum_warning=60,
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
            minimum=1,
            maximum_warning=FREE_MODEL_MAX_INPUT_CHARS,
            integer=True,
            errors=errors,
            warnings=warnings,
        )
        _check_limit(
            groq_data,
            "TIMEOUT_SECONDS",
            "`providers/groq.env`",
            default=DEFAULT_TIMEOUT_SECONDS,
            minimum=1,
            maximum_warning=120,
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
