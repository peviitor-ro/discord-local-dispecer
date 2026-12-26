# 🔌 `providers/` — provideri LLM (GroqCloud) și configurare

Folderul `providers/` conține integrarea cu **GroqCloud** și șablonul de configurare a acesteia. v0.0.2 este **Groq-only**; contractul `ProviderResponse` e pregătit însă pentru mai mulți provideri în versiuni viitoare.

## Ce conține

| Fișier | Rol | Urmărit de Git? |
| --- | --- | --- |
| `groq.py` | `GroqConfig.from_env()`, `GroqProvider` (client `httpx.AsyncClient` partajat), `generate()`, `_cli()`, `ProviderResponse`, `API_URL`, `DEFAULT_MODEL`, `DEFAULT_SYSTEM_PROMPT`, `PROVIDER_NOT_CONFIGURED_MESSAGE`. | Da (sursă de adevăr) |
| `groq.env.example` | Șablon cu cheile necesare și defaulturile sigure. `install.sh` îl generează doar dacă lipsește. | Da |
| `groq.env` | **Configurarea ta locală**, cu cheia reală (`chmod 600`). | **Nu** (secret) |
| `__init__.py` | Marchează pachetul Python. | Da |

## Regula esențială: fișierul nu e suficient — ordinea explicită decide ce e activ

**Nu există auto-discovery de provideri.** Nu e suficient să scrii un `providers/foo.py`:

1. Providerul trebuie **adăugat explicit în ordinea de activare** din `discord-agent.py` (importul modulului și parametrul `provider_call=...` transmis lui `AgentHandler` / `build_client`, respectiv ordinea unui eventual lanț de fallback).
2. Un fișier `.py` prezent în `providers/` care **nu figurează în acea ordine este complet ignorat** — nu e încărcat, nu e apelat și **nu intră nici ca fallback** dacă providerul principal dă eroare. Prezența fișierului pe disc nu înseamnă că e activ.
3. Invers, **cum dezactivezi un provider chiar dacă fișierul rămâne pe disc**: îl scoți (sau comentezi) din ordinea explicită din `discord-agent.py` / din lanțul de fallback. Odată scos din ordine, codul nu îl mai folosește, chiar dacă fișierul există în folder.
4. `install.sh` doar **verifică prezența** fișierelor din lista `required` (e.g. `providers/groq.py`); nu le înregistrează și nu le execută. `tests/check_config.py` validează variabilele din `providers/groq.env`, nu modulele Python.

> Pe scurt: **ordinea explicită din `discord-agent.py` e singura sursă de activare; fișierele din `providers/` sunt doar implementări disponibile, nu și activate.** Aceeași regulă de principiu se aplică și comenzilor (vezi `commands/README.md`).

## La ce e bun acest folder

- **Contract comun**: `ProviderResponse(ok, text, error, status_code, retry_after)` normalizează răspunsul, indiferent de furnizor; `commands/dispatch.py` și `!check` nu știu ce API e în spate.
- **Injectare testabilă**: `AgentHandler(provider_call=...)` primește funcția de generare, deci testele folosesc un provider fals, fără rețea și fără chei reale.
- **Izolarea secretelor**: cheia e citită doar din `providers/groq.env` (local, `chmod 600`), iar erorile brute / răspunsurile HTTP nu ajung pe Discord sau în loguri — trec prin `SecretRegistry` și `SAFE_ERROR_MESSAGES`.

## Setări (`providers/groq.env`)

| Variabilă | Default | Rol |
| --- | --- | --- |
| `GROQ_API_KEY` | *(gol — obligatoriu)* | Cheia API GroqCloud; fără ea, `generate()` întoarce `PROVIDER_NOT_CONFIGURED_MESSAGE`. |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | ID-ul modelului. Vezi [deprecierile Groq](https://console.groq.com/docs/deprecations) înainte de a-l schimba (`llama-3.3-70b-versatile` a fost retras → HTTP 404, #52). |
| `MAX_INPUT_CHARS` | `8000` | Limită de input; mesajele mai lungi sunt trunchiate cu avertisment. |
| `MAX_OUTPUT_TOKENS` | `4096` | Numărul maxim de tokenuri cerute în răspuns. |
| `TIMEOUT_SECONDS` | `25` | Timeout ferm al cererii HTTP către `https://api.groq.com/openai/v1/chat/completions`. |

Defaulturile și minimele sunt în **`security/config.py`** (sursă unică de adevăr, partajată cu `ResourceLimits`, `GroqConfig` și `tests/check_config.py` — #34).

## Cum se configurează

1. Obține cheia din [Groq Console → API Keys](https://console.groq.com/keys) → **Create API Key** (copiată imediat, se arată o singură dată). **Nu o lipi în chat, Issue sau către un LLM**; dacă ai partajat-o, reseteaz-o în consolă.
2. Rulează `./install.sh` într-un terminal real (pasul 4 cere `GROQ_API_KEY` fără s-o afișeze) sau `./install.sh --renew` pentru a o schimba. Valorile se scriu în `providers/groq.env` cu `chmod 600`.
3. Validează: `uv run tests/check_config.py`, apoi `!check` în Discord → `✅ Conexiune Groq: OK` + latență + model + `pong`.
4. La HTTP 429 (cotă/limită de rată), `dispatch_message` prelungește cooldown-ul cu `retry-after`; botul rămâne funcțional.

Detalii pentru utilizatori în `README.md`, secțiunile **Instalare** și **GroqCloud — setări**.

## Cum se adaugă un provider nou (extindere)

1. Creează `providers/<nume>.py` cu un client async care întoarce **`ProviderResponse`** (importat din `providers.groq` sau mutat într-un modul comun):
   - `ok: bool`, `text: str`, `error: str | None`, `status_code: int | None`, `retry_after: float | None`;
   - citește cheia dintr-un fișier local `*.env` (niciodată din cod/argumenți/loguri), folosește `security/config.py` pentru parse/limite;
   - pe eroare întoarce doar mesaje sigure din `SAFE_ERROR_MESSAGES` / `friendly_error_message()`, fără body HTTP sau stack trace.
2. **Adaugă-l în ordinea explicită din `discord-agent.py`**: importă `generate` (sau clasa providerului) și setează `provider_call=` / ordinea lanțului de fallback acolo unde vrei să ruleze (înainte sau după Groq). Fără acest pas, fișierul e ignorat — inclusiv ca fallback.
3. Dacă ai adăugat variabile noi de configurare, sincronizează `*.env.example`, `install.sh` și `tests/check_config.py` + adaugă test anti-drift (regulă în `AGENTS.md`).
4. Adaugă teste unitare în `tests/test_groq_provider.py` / un nou `tests/test_<nume>_provider.py`, cu client HTTP mockat, fără rețea și fără secrete reale.

## Cum se dezactivează un provider (fără să ștergi fișierul)

Scoate-l din ordinea explicită din `discord-agent.py` (import + `provider_call=` / lanț de fallback). Fișierul poate rămâne în `providers/` pentru referință sau pentru reactivare ulterioară: **nefiind în ordine, nu e activat și nu e folosit ca fallback**. Pentru dezactivare temporară, comentă linia respectivă și lasă un comment scurt cu motivul.

> Atenție: `providers/groq.py` e în lista `required` a `install.sh` (v0.0.2 e Groq-only). Scoaterea lui din ordinea de activare oprește apelurile către Groq, dar `check_config` încă validează `providers/groq.env` atâta timp cât fișierul există.
EOF