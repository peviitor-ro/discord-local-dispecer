# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "httpx",
# ]
# ///

"""Discord Bridge · Provider Groq async (v0.0.2, #4) — contract standardizat pentru v1.0.

Citește ``providers/groq.env`` și ``rol_agent.info``, trimite request-uri
prin ``httpx.AsyncClient`` (cu pooling / client injectabil) și returnează
întotdeauna un ``ProviderResponse`` normalizat, fără secrete în text.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from security.env import read_env_values  # noqa: E402
from security.redaction import (  # noqa: E402
    SecretRegistry,
    configure_safe_logging,
    redact_exception,
)
from security.resource_guards import (  # noqa: E402
    DEFAULT_MAX_INPUT_CHARS,
    DEFAULT_TIMEOUT_SECONDS,
    extract_retry_after,
    extract_status_code,
    safe_error_message,
    truncate_input,
)

MAIN_ENV = ROOT_DIR / ".env"
GROQ_ENV = Path(__file__).resolve().parent / "groq.env"
ROLE_FILE = ROOT_DIR / "rol_agent.info"

API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "llama-3.3-70b-versatile"
DEFAULT_MAX_OUTPUT_TOKENS = 4096
DEFAULT_SYSTEM_PROMPT = "Ești un asistent tehnic care răspunde scurt, clar, în limba română."
PROVIDER_NOT_CONFIGURED_MESSAGE = "⚠️ Providerul Groq nu este configurat (lipsește cheia API)."

logger = logging.getLogger("discord_bridge.providers.groq")


@dataclass(frozen=True)
class ProviderResponse:
    """Contract comun pentru toate provider-ele (extensibil în v1.0)."""

    ok: bool
    text: str
    error: str | None = None
    status_code: int | None = None
    retry_after: float | None = None


@dataclass(frozen=True)
class GroqConfig:
    api_key: str = ""
    model: str = DEFAULT_MODEL
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_env(cls, env_path: Path | str = GROQ_ENV) -> "GroqConfig":
        data = read_env_values(env_path)
        return cls(
            api_key=(data.get("GROQ_API_KEY") or "").strip(),
            model=(data.get("GROQ_MODEL") or "").strip() or DEFAULT_MODEL,
            max_input_chars=_parse_int(data.get("MAX_INPUT_CHARS"), DEFAULT_MAX_INPUT_CHARS),
            max_output_tokens=_parse_int(data.get("MAX_OUTPUT_TOKENS"), DEFAULT_MAX_OUTPUT_TOKENS),
            timeout_seconds=_parse_float(data.get("TIMEOUT_SECONDS"), DEFAULT_TIMEOUT_SECONDS),
        )


def _parse_int(raw: str | None, default: int) -> int:
    value = (raw or "").strip()
    if not value or not (value.isascii() and value.isdigit()):
        return default
    parsed = int(value)
    return parsed if parsed > 0 else default


def _parse_float(raw: str | None, default: float) -> float:
    try:
        value = float((raw or "").strip())
    except (TypeError, ValueError):
        return default
    return value if 0.1 <= value < float("inf") else default


def load_system_prompt(role_path: Path | str = ROLE_FILE) -> str:
    """System prompt din rol_agent.info, cu fallback sigur dacă e gol/lipsă."""
    try:
        content = Path(role_path).read_text(encoding="utf-8").strip()
    except OSError:
        content = ""
    if not content:
        logger.warning("rol_agent.info gol sau lipsă; se folosește system prompt-ul implicit.")
        return DEFAULT_SYSTEM_PROMPT
    return content


class GroqProvider:
    """Client Groq async cu ``httpx.AsyncClient`` injectabil (connection pooling)."""

    def __init__(
        self,
        config: GroqConfig | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        system_prompt: str | None = None,
        secrets: SecretRegistry | None = None,
    ) -> None:
        self.config = config or GroqConfig.from_env()
        self._client = client
        self._owns_client = client is None
        self._system_prompt = system_prompt if system_prompt is not None else load_system_prompt()
        self._secrets = secrets or SecretRegistry.from_env(MAIN_ENV, GROQ_ENV)

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.config.timeout_seconds))
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def generate(
        self,
        prompt: str,
        system_prompt: str | None = None,
    ) -> ProviderResponse:
        """Trimite promptul către Groq și întoarce un răspuns normalizat, fără secrete."""
        if not self.config.api_key:
            logger.error("Provider Groq ne-configurat: GROQ_API_KEY lipsește.")
            return ProviderResponse(
                ok=False,
                text="",
                error=PROVIDER_NOT_CONFIGURED_MESSAGE,
            )

        content, _ = truncate_input(prompt, self.config.max_input_chars)
        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt or self._system_prompt},
                {"role": "user", "content": content},
            ],
            "max_tokens": self.config.max_output_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        try:
            response = await self.client.post(API_URL, json=payload, headers=headers)
            status = response.status_code
            if status != 200:
                retry_after = extract_retry_after(response)
                logger.error("Groq HTTP %s (fără body în log).", status)
                return ProviderResponse(
                    ok=False,
                    text="",
                    error=safe_error_message(RuntimeError("groq_http_error"), status_code=status),
                    status_code=status,
                    retry_after=retry_after,
                )

            data = response.json()
            text = data["choices"][0]["message"]["content"]
            if not isinstance(text, str):
                raise ValueError("Răspuns Groq fără conținut text")
            return ProviderResponse(ok=True, text=text)
        except Exception as exc:
            # Logăm doar text redactat; pe Discord/în ProviderResponse nu ajunge niciodată
            # mesajul brut al excepției sau body-ul răspunsului HTTP.
            logger.error("Eroare Groq: %s", redact_exception(exc, self._secrets))
            status_code = extract_status_code(exc)
            retry_after = extract_retry_after(exc)
            return ProviderResponse(
                ok=False,
                text="",
                error=safe_error_message(exc, status_code=status_code),
                status_code=status_code,
                retry_after=retry_after,
            )


_shared_provider: GroqProvider | None = None


def get_provider() -> GroqProvider:
    """Provider partajat pentru connection pooling între mesaje."""
    global _shared_provider
    if _shared_provider is None:
        _shared_provider = GroqProvider()
    return _shared_provider


async def generate(prompt: str, system_prompt: str | None = None) -> ProviderResponse:
    """Entrypoint standardizat pentru agenți/comenzi (#5)."""
    return await get_provider().generate(prompt, system_prompt=system_prompt)


async def close_client() -> None:
    """Închide clientul partajat la oprirea agentului."""
    global _shared_provider
    if _shared_provider is not None:
        await _shared_provider.aclose()
        _shared_provider = None


async def _cli() -> int:
    configure_safe_logging(SecretRegistry.from_env(MAIN_ENV, GROQ_ENV))
    prompt = " ".join(sys.argv[1:]) or ("" if sys.stdin.isatty() else sys.stdin.read().strip())
    if not prompt:
        print("⚠️ Trimite un prompt ca argument sau pe stdin.", file=sys.stderr)
        return 2
    try:
        result = await generate(prompt)
    finally:
        await close_client()
    if result.ok:
        print(result.text)
        return 0
    print(result.error or "⚠️ Eroare temporară.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(_cli()))
