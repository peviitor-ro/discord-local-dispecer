# 🧩 `commands/` — comenzi și dispecer de mesaje

Pachetul `commands/` conține logica de **interpretare, verificare și distribuire** a mesajelor agentului, separată de `discord.py`. Tot ce e aici e Python pur (cu injectare de dependențe), deci poate fi testat unitar **fără rețea și fără un client Discord real**.

## Ce conține

| Fișier | Rol |
| --- | --- |
| `dispatch.py` | `dispatch_message()`: aplică cooldown-ul, trunchierea la `MAX_INPUT_CHARS`, apelează providerul injectat, redactează răspunsul, îl împarte în bucăți sigure pentru Discord (`split_for_discord`, max 1900 caractere / 3 chunk-uri) și traduce erorile în mesaje sigure (`SAFE_ERROR_MESSAGES`). La HTTP 429 returnează `cooldown_extend` din `retry-after`. |
| `registry.py` | `Command` (nume, handler async, descriere) și `CommandRegistry` (`register`, `get`, `list_names`, `list_descriptions`). Comenzile sunt identify după prefixul `!`. |
| `help.py` | `register_help()`: comanda `!help` — listează comenzile active și rolul agentului din `rol_agent.info`, cu redactarea secretelor. |
| `check.py` | `register_check()`: comanda `!check` — health-check real prin lanțul de fallback OpenRouter → Groq. Afișează `🔁 Ordine fallback: ...` (din `PROVIDER_ORDER`), starea și latența fiecărui provider (`✅ <provider>: OK (...)`, `❌ <provider>: eșec (...)`), modelul câștigător, secțiunea „Modele configurate” (modelul setat în env + status configurat/neconfigurat, fără chei), gărzi active și răspuns de test. Rulează **prin `dispatch_message`** cu `provider_calls` injectat (#37, #97, #101), fără gărzi duplică și cu un singur apel de dispecere (o singură cooldown, redacție și paginare). |
| `task.py` | `register_task()`: comanda `!task <cerere>` — rulează promptul prin `opencode run --auto`, cu fallback automat la `kilo run --auto` la limită zilnică sau CLI lipsă (#107, #108; `agy` urmează în #106), folosind rolul din `rol_agent.info` + instrucțiunile tool-urilor din `tools/github.py` și `tools/age.py` (#117). Ordinea/activarea providerilor vine din `TASK_PROVIDERS` (`.env`, #110). Trecând prin `dispatch_message`, primește aceleași gărzi; dacă tot lanțul e limitat, întoarce `429` → mesaj sigur. `provider_call` e injectabil, deci testabil fără subprocess real. |
| `github.py` | `register_github()`: comanda `!github <cerere>` — acțiuni GitHub prin providerii configurați din `TASK_PROVIDERS` (OpenCode → Kilo) cu fallback final la `agy` (Antigravity CLI) la limită zilnică / CLI lipsă (#111). Folosește `build_task_prompt` (rol + instrucțiunile `tools/github.py`) și trece prin `dispatch_message` (cooldown, trunchiere, redacție, paginare). `provider_call`/`chain` sunt injectabile, deci testabil fără subprocess. |
| `update_llms.py` | `register_update_llms()`: comanda `!update-llms` (#105) — interoghează catalogul live Groq/OpenRouter și actualizează doar linia `GROQ_MODEL` / `OPENROUTER_MODEL` când modelul configurat e deprecat; cheile și restul fișierului rămân intacte, iar pe eroare de catalog configurația nu e atinsă. Clientul HTTP și căile `.env` sunt injectabile, deci testabil fără rețea. |
| `__init__.py` | Marchează pachetul Python. |

## La ce e bun

- **Separare de transport**: `discord-agent.py` se ocupă doar de Discord (`on_message`, `typing`, `allowed_mentions=none()`), iar aici rămâne logica pură, testabilă.
- **Gărzi într-un singur loc**: orice mesaj care trece prin `dispatch_message` primește aceleași protecții (anti-spam, limită de input, redacție, paginare, mesaje de eroare sigure) — nu se pot ocoli prin comenzi noi.
- **Extensibil fără a modifica handlerul Discord**: comenzile se adaugă în registry, iar `!help` le afișează automat descrierile.
- **Mediu minim pentru CLI-uri (#142)**: `task_env()` nu copiază `os.environ`; transmite subprocesselor doar variabilele din `TASK_ENV_ALLOWLIST` (`PATH`, `HOME`, `USER`, `LOGNAME`, `LANG`, `LC_*`, `LC_ALL`, `TMPDIR`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `GH_CONFIG_DIR`, `GIT_CONFIG_GLOBAL`, `XDG_CONFIG_HOME`) plus `XDG_CACHE_HOME`/`XDG_DATA_HOME` în directorul proiectului, pentru a nu expune tokeni sau alte secrete moștenite.

## Setări care influențează `commands/`

| Setare | Fișier | Cum afectează |
| --- | --- | --- |
| `COOLDOWN_SECONDS` | `.env` | Interval minim între mesaje (`Cooldown`); `dispatch_message` și `!check` ignoră mesajele din fereastră. |
| `TASK_PROVIDERS` | `.env` | Listă opțională separată prin virgule (`opencode,kilo`) care setează ordinea și activarea providerilor pentru `!task` și `!github` (#110, #111; `!github` adaugă `agy` ca fallback final); numele necunoscute se ignoră, iar lista goală/invalidă revine la default. |
| `MAX_INPUT_CHARS` | `providers/groq.env` (global, pentru `dispatch_message`) | Trunchierea inputului înainte de provider, cu avertisment pe Discord. `MAX_INPUT_CHARS` din `providers/openrouter.env` limitează separat cererea către OpenRouter (#85). |
| `TIMEOUT_SECONDS` | `providers/groq.env` (global, pentru `ResourceLimits` / `!check`) | Timeout de referință al gărzilor; la expirare se trimite mesaj controlat. `TIMEOUT_SECONDS` din `providers/openrouter.env` setează timeout-ul clientului HTTP OpenRouter (#85). |
| `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | `providers/openrouter.env` | Primul provider încercat de `!check` și de mesaje; la eroare se face fallback la Groq. |
| `GROQ_API_KEY`, `GROQ_MODEL` | `providers/groq.env` | Provider de fallback; `!check` îl folosește dacă OpenRouter nu răspunde. |
| `DISCORD_CHANNEL_ID`, `DISCORD_USER_ID` | `.env` | Allowlist-ul din `security/allowlist.py` filtrează mesajele **înainte** să ajungă la comenzi. |

Defaulturile și limitele sunt definite într-un singur loc: `security/config.py` (shared cu `tests/check_config.py`).

## Cum se configurează / cum se activează o comandă

**Nu există auto-discovery**: un fișier `.py` pus în `commands/` nu devine automat o comandă activă. Trebuie înregistrat explicit în `build_command_registry()` din `discord-agent.py`:

```python
# discord-agent.py → build_command_registry()
register_help(registry, role_text, secrets=secrets)
register_check(registry, provider_calls={"openrouter": openrouter_generate, "groq": groq_generate}, cooldown=cooldown, ...)
register_task(registry, role_text=role_text, cooldown=cooldown, limits=limits, secrets=secrets, logger=logger)
register_github(registry, role_text=role_text, logger=logger, secrets=secrets, cooldown=cooldown, limits=limits)
# aici se adaugă și comanda nouă: register_my_command(registry, ...)
```

În fișierul noii comenzi:

```python
from commands.registry import Command, CommandRegistry

def register(registry: CommandRegistry, ...) -> None:
    async def handler(content: str) -> str:
        # folosește primitivele din dispatch_message / truncate_input / secrets.redact
        return "răspuns sigur, fără secrete"

    registry.register(Command(name="nume", handler=handler, description="ce face"))
```

Reguli pentru o comandă nouă:
1. Numele se potrivește după prefixul `!` (`content.startswith("!")` în `AgentHandler.on_message`).
2. Handlerul e `async` și primește textul complet al mesajului; întoarce `str` (sau `""` dacă nu trebuie să răspundă, ex. cooldown activ).
3. **Nu** afișa erori brute, stack trace sau valori din `.env`: folosește `secrets.redact()`, `friendly_error_message()` / `safe_error_message()` din `security/`.
4. Dacă interacționezi cu un provider, trece prin `dispatch_message` pentru a nu ocoli gărzile; `!help` preia automat descrierea din `Command.description`.
5. Adaugă teste unitare în `tests/test_commands.py` (fără rețea).

## Cum se dezactivează o comandă

Scoate (sau comentează) linia de `register_*` din `build_command_registry()` în `discord-agent.py`. **Fișierul poate rămâne în `commands/`**: fără înregistrare în registry el nu e încărcat și nu e apelabil; la `!nume` botul răspunde `⚠️ Comandă necunoscută: !nume`. `!help` nu o mai listează.

## Extindere în alte versiuni

- Paginarea și reziliența răspunsurilor de comenzi sunt urmărite în #35.
