# 🔌 `providers/` — provideri LLM (OpenRouter + GroqCloud) și configurare

Folderul `providers/` conține integrarea cu **OpenRouter** (prioritar) și **GroqCloud** (fallback). Documentația corespunde versiunii **v0.1** (`pyproject.toml: 0.1`); fallback-ul explicit `OpenRouter → Groq` a fost introdus în `v0.0.3` (`providers/fallback.py`), iar în v0.1 lanțul are un buget global și propagă `retry-after` (#132/#133). În cadrul fiecărui provider o coadă de modele free (`DEFAULT_FREE_MODELS` pentru OpenRouter, `DEFAULT_FALLBACK_MODELS` pentru Groq).

## Ce conține

| Fișier | Rol | Urmărit de Git? |
| --- | --- | --- |
| `base.py` | `ProviderResponse` (contract comun, cu `provider`/`model`), `max_retry_after()` (#133) și `load_system_prompt()`. | Da (sursă de adevăr) |
| `openrouter.py` | `OpenRouterConfig.from_env()`, `OpenRouterProvider`, `generate()`, `generate_with_fallback()` (#102), `API_URL`, `DEFAULT_MODEL` (`openrouter/free`), `DEFAULT_FREE_MODELS`. | Da |
| `openrouter.env.example` / `openrouter.env` | Șablon / configurare locală (`OPENROUTER_API_KEY`, `OPENROUTER_MODEL`). | Da / **Nu** (secret) |
| `groq.py` | `GroqConfig.from_env()`, `GroqProvider` (client `httpx.AsyncClient` partajat), `generate()`, `generate_with_fallback()` (#66), `DEFAULT_FALLBACK_MODELS`, `_cli()`. Importă `ProviderResponse` din `base.py`. | Da (sursă de adevăr) |
| `groq.env.example` / `groq.env` | Șablon / configurare locală (`GROQ_API_KEY`, `GROQ_MODEL`). | Da / **Nu** (secret) |
| `fallback.py` | `PROVIDER_ORDER` (`openrouter`, `groq`), `generate()` (lanțul OpenRouter → Groq sub buget global `FALLBACK_BUDGET_SECONDS`, cu `budget_seconds` opțional și propagarea `retry_after` #132/#133/#175), `close_clients()`. | Da |
| `__init__.py` | Marchează pachetul Python. | Da |

## Regula esențială: fișierul nu e suficient — ordinea explicită decide ce e activ

**Nu există auto-discovery de provideri.** Nu e suficient să scrii un `providers/foo.py`:

1. Providerul trebuie **adăugat explicit în ordinea de activare** din `providers/fallback.py` (`PROVIDER_ORDER`), iar `discord-agent.py` injectează `providers.fallback.generate` ca `provider_call` în `AgentHandler` / `build_client`.
2. Un fișier `.py` prezent în `providers/` care **nu figurează în acea ordine este complet ignorat** — nu e încărcat, nu e apelat și **nu intră nici ca fallback** dacă providerul principal dă eroare. Prezența fișierului pe disc nu înseamnă că e activ.
3. Invers, **cum dezactivezi un provider chiar dacă fișierul rămâne pe disc**: îl scoți (sau comentezi) din `PROVIDER_ORDER` în `providers/fallback.py`. Odată scos din ordine, codul nu îl mai folosește, chiar dacă fișierul există în folder.
4. `install.sh` doar **verifică prezența** fișierelor din lista `required` (e.g. `providers/groq.py`); nu le înregistrează și nu le execută. `tests/check_config.py` validează variabilele din `providers/openrouter.env` și `providers/groq.env`, nu modulele Python.

> Pe scurt: **`PROVIDER_ORDER` din `providers/fallback.py` + injectarea lui `fallback.generate` în `discord-agent.py` sunt singura sursă de activare; fișierele din `providers/` sunt doar implementări disponibile, nu și activate.** Aceeași regulă de principiu se aplică și comenzilor (vezi `commands/README.md`).

## La ce e bun acest folder

- **Contract comun**: `ProviderResponse(ok, text, error, status_code, retry_after, provider, model)` normalizează răspunsul, indiferent de furnizor; `commands/dispatch.py` și `!check` nu știu ce API e în spate.
- **Injectare testabilă**: `AgentHandler(provider_call=...)` primește funcția de generare, deci testele folosesc un provider fals, fără rețea și fără chei reale.
- **Izolarea secretelor**: cheile sunt citite doar din `providers/openrouter.env` / `providers/groq.env` (local, `chmod 600`), iar erorile brute / răspunsurile HTTP nu ajung pe Discord sau în loguri — trec prin `SecretRegistry` și `safe_error_message()`.

## Setări (`providers/openrouter.env`, `providers/groq.env`)

| Variabilă | Default | Rol |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | *(gol — opțional)* | Cheia OpenRouter; fără ea, fallback-ul sare la Groq. |
| `OPENROUTER_MODEL` | `openrouter/free` | Router gratuit OpenRouter; poți specifica orice ID din catalog (`*:free`). Pe erori retryable se încearcă apoi coada `DEFAULT_FREE_MODELS` din `openrouter.py`: `openrouter/free`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, `nvidia/nemotron-3.5-lightning:free`, `liquid/lfm-3-1.7b:free`. |
| `GROQ_API_KEY` | *(gol — opțional dacă OpenRouter e configurat)* | Cheia API GroqCloud; fără ea, Groq întoarce `PROVIDER_NOT_CONFIGURED_MESSAGE` și este sărit de fallback (ordinea rămâne OpenRouter → Groq, deci rămâne doar OpenRouter dacă e configurat). |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | ID-ul modelului. Lista de fallback (`DEFAULT_FALLBACK_MODELS` în `groq.py`): `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`. Vezi [deprecierile Groq](https://console.groq.com/docs/deprecations) înainte de a-l schimba. |
| `MAX_INPUT_CHARS` | `8000` | Limită de input citită din fișierul fiecărui provider pentru cererea HTTP a acelui provider; limita globală aplicată de `dispatch_message` / `ResourceLimits` se citește din `providers/groq.env` (#85). |
| `MAX_OUTPUT_TOKENS` | `4096` | Numărul maxim de tokenuri cerute în răspuns. |
| `TIMEOUT_SECONDS` | `25` | Timeout ferm al cererii HTTP către `https://openrouter.ai/api/v1/chat/completions` sau `https://api.groq.com/openai/v1/chat/completions`. |

Defaulturile și minimele sunt în **`security/config.py`** (sursă unică de adevăr, partajată cu `ResourceLimits`, `OpenRouterConfig`/`GroqConfig` și `tests/check_config.py` — #34). Bugetul global al lanțului nu e variabilă de env: `generate()` îl derivă din `TIMEOUT_SECONDS` al ambilor provideri (minim 30s; constanta implicită `FALLBACK_BUDGET_SECONDS`), iar `generate(budget_seconds=...)` îl poate suprascrie (#132/#175).

## Cum se configurează

1. Obține cheile: [OpenRouter → Keys](https://openrouter.ai/keys) (`OPENROUTER_API_KEY`) și/sau [Groq Console → API Keys](https://console.groq.com/keys) (`GROQ_API_KEY`). **Nu le lipi în chat, Issue sau către un LLM**; dacă ai partajat-o, reseteaz-o imediat.
2. Rulează `./install.sh` într-un terminal real (pasul 5 cere `OPENROUTER_API_KEY`, pasul 4 `GROQ_API_KEY`, ambele fără afișare) sau `./install.sh --renew` pentru a le schimba. Valorile se scriu în `providers/openrouter.env`, respectiv `providers/groq.env`, cu `chmod 600`.
3. Validează: `uv run tests/check_config.py`, apoi `!check` în Discord → `🔍 **!check — Health Check**`, `🔁 Ordine fallback: OpenRouter → Groq`, `✅ <provider>: OK (<latency> ms, <model>)` / `❌ <provider>: eșec (...)`, secțiunea „Modele configurate” (fără chei), statutul CLI-urilor și `💬 Răspuns de test:` cu `pong`.
4. La HTTP 429 (cotă/limită de rată), `fallback.py` trece la următorul provider / model; dacă toate eșuează, `dispatch_message` prelungește cooldown-ul cu `retry-after`; botul rămâne funcțional.
5. Upgrade de la v0.0.3 (sau orice versiune anterioară): `./install.sh --upgrade` păstrează cheile existente și întreabă doar `OPENROUTER_API_KEY` (vezi `README.md`).

Detalii pentru utilizatori în `README.md`, secțiunile **Instalare** și **GroqCloud — setări**.

## Cum se adaugă un provider nou (extindere)

1. Creează `providers/<nume>.py` cu un client async care întoarce **`ProviderResponse`** (importat din `providers.base`):
   - `ok: bool`, `text: str`, `error: str | None`, `status_code: int | None`, `retry_after: float | None`, `provider: str`, `model: str`;
   - citește cheia dintr-un fișier local `*.env` (niciodată din cod/argumenți/loguri), folosește `security/config.py` pentru parse/limite;
   - pe eroare întoarce doar mesaje sigure din `safe_error_message()` / `friendly_error_message()`, fără body HTTP sau stack trace.
2. **Adaugă-l în `PROVIDER_ORDER` din `providers/fallback.py`** și implementează `_call()` pentru numele său. Fără acest pas, fișierul e ignorat — inclusiv ca fallback.
3. Dacă ai adăugat variabile noi de configurare, sincronizează `*.env.example`, `install.sh` și `tests/check_config.py` + adaugă test anti-drift (regulă în `AGENTS.md`).
4. Adaugă teste unitare în `tests/test_groq_provider.py` / un nou `tests/test_<nume>_provider.py`, cu client HTTP mockat, fără rețea și fără secrete reale.

## Cum se dezactivează un provider (fără să ștergi fișierul)

Scoate-l din `PROVIDER_ORDER` în `providers/fallback.py`. Fișierul poate rămâne în `providers/` pentru referință sau pentru reactivare ulterioară: **nefiind în ordine, nu e activat și nu e folosit ca fallback**. Pentru dezactivare temporară, comentă linia respectivă și lasă un comment scurt cu motivul.

> Atenție: `providers/groq.py` și `providers/openrouter.py` sunt în lista `required` a `install.sh`. Scoaterea unuia din `PROVIDER_ORDER` oprește apelurile către acel provider, dar `check_config` încă validează fișierul `*.env` corespunzător când există.
