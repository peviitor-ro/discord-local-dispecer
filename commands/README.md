# 🧩 `commands/` — comenzi și dispecer de mesaje

Pachetul `commands/` conține logica de **interpretare, verificare și distribuire** a mesajelor agentului, separată de `discord.py`. Tot ce e aici e Python pur (cu injectare de dependențe), deci poate fi testat unitar **fără rețea și fără un client Discord real**.

## Ce conține

| Fișier | Rol |
| --- | --- |
| `dispatch.py` | `dispatch_message()`: aplică cooldown-ul, trunchierea la `MAX_INPUT_CHARS`, apelează providerul injectat, redactează răspunsul, îl împarte în bucăți sigure pentru Discord (`split_for_discord`, max 1900 caractere / 3 chunk-uri) și traduce erorile în mesaje sigure (`SAFE_ERROR_MESSAGES`). La HTTP 429 returnează `cooldown_extend` din `retry-after`. |
| `registry.py` | `Command` (nume, handler async, descriere) și `CommandRegistry` (`register`, `get`, `list_names`, `list_descriptions`). Comenzile sunt identify după prefixul `!`. |
| `help.py` | `register()`: comanda `!help` — listează comenzile active și rolul agentului din `rol_agent.info`, cu redactarea secretelor și aceeași gardă de cooldown (#138). |
| `check.py` | `register()`: comanda `!check` — health-check real prin lanțul de fallback OpenRouter → Groq. Afișează `🔁 Ordine fallback: ...` (din `PROVIDER_ORDER`), starea și latența fiecărui provider (`✅ <provider>: OK (...)`, `❌ <provider>: eșec (...)`), modelul câștigător, secțiunea „Modele configurate” (modelul setat în env + status configurat/neconfigurat, fără chei), secțiunea `🛠️ CLI-uri:` (sonde reale `gh`/`agy` pentru autentificare și cotă, `opencode`/`kilo` doar instalat/neinstalat, rulare secvențială auth → cotă cu timeout 10s per subproces), gărzi active și răspuns de test. Rulează **prin `dispatch_message`** cu `provider_calls` injectat (#37, #97, #101), fără gărzi duplică și cu un singur apel de dispecere (o singură cooldown, redacție și paginare). |
| `task.py` | `register()`: comanda `!task <cerere>` — rulează promptul prin `opencode run --auto`, cu fallback automat la `kilo run --auto` și apoi la `agy -p ... --mode auto` la limită zilnică sau CLI lipsă (#107, #108, #224), folosind rolul din `rol_agent.info` + instrucțiunile tool-urilor din `tools/github.py` și `tools/age.py` (#117). Ordinea/activarea providerilor vine din `TASK_PROVIDERS` (`.env`, #110); mediul subprocesselor e filtrat prin `task_env()` (#142). Conține și `CliLimitRegistry` (#214): reține limitele CLI între comenzi și reporniri (`.opencode-data/cli-limits.json`, atomic, `0600`), sare peste CLI-urile în backoff (durata din `retry-after` sau 15 min default) și șterge marcajul la primul succes. Trecând prin `dispatch_message`, primește aceleași gărzi; dacă tot lanțul e limitat, întoarce `429` → mesaj sigur (fără `retry_after` spre cooldown-ul global al botului). `provider_call` și `limit_registry` sunt injectabile, deci testabil fără subprocess real. |
| `github.py` | `register()`: comanda `!github <cerere>` — acțiuni GitHub prin providerii configurați din `TASK_PROVIDERS` (OpenCode → Kilo) cu fallback final la `agy` (Antigravity CLI) la limită zilnică / CLI lipsă (#111, #120). Folosește `build_task_prompt` (rol + instrucțiunile `tools/github.py`), partajează `CliLimitRegistry` cu `!task` (#214) și trece prin `dispatch_message` (cooldown, trunchiere, redacție, paginare). `provider_call`/`chain`/`limit_registry` sunt injectabile, deci testabil fără subprocess. |
| `heal.py` | `register()`: comanda `!heal` (#219, #241, #242, #257) — construiește transcriptul redactat din ultimele 50 de mesaje (`HEAL_CHANNEL` setat de `AgentHandler`), cu ID-ul Discord `[id=…]` și data/ora locală pe fiecare linie, și trimite un prompt cu schema JSON explicită și regulă read-only prin `run_task_chain` (OpenCode → Kilo → `agy`, cu `limit_registry` partajat). Creează efectiv issue-uri GitHub (`issue_create_args` + `run_argv`, titlu `[bug] …`, label `bug`) doar pentru `root_cause_confirmed is True` cu `code_refs` existente în repo și `message_ids` numerice prezente în transcript (timestamp-urile și ID-urile inventate sunt filtrate). Deduplică atât față de issue-urile `bug` deschise (citite prin `gh issue list --label bug --state open` după marcajul `<!-- bridge-heal: … -->` și suprapunerea ID-urilor de mesaje), cât și în interiorul aceleiași rulări, și creează cel mult `MAX_ISSUES = 3` issue-uri **noi** per rulare. Aplică direct `cooldown.allow()` (nu trece prin `dispatch_message` și nu folosește `rol_agent.info`) și nu întoarce erori brute: `RATE_LIMIT_MESSAGE` pe 429, mesaj generic la eșec de analiză/istoric și loguri cu `redact_exception` (inclusiv la `gh issue create` eșuat). |
| `update_llms.py` | `register()`: comanda `!update-llms` (#105) — interoghează catalogul live Groq/OpenRouter și actualizează doar linia `GROQ_MODEL` / `OPENROUTER_MODEL` când modelul configurat e deprecat; cheile și restul fișierului rămân intacte, iar pe eroare de catalog configurația nu e atinsă. Clientul HTTP și căile `.env` sunt injectabile, deci testabil fără rețea. |
| `version.py` | `register()`: comanda `!version` (#202, #256) — capturează o singură dată la `register()` (pornirea procesului, o dată cu `build_command_registry`) versiunea din `pyproject.toml` (`tomllib`, fără constantă duplicată) și commitul (`git describe --tags --always`, timeout 2s, fără shell) și le afișează ca buildul **procesului în execuție**, alături de folder (`ROOT_DIR.name`) și serviciul (`<folder>.service`), hostname, versiune Python și `PROVIDER_ORDER`. La fiecare apel citește din nou commitul de pe disc: dacă diferă de cel de la pornire (ex. `git pull` fără restart), adaugă o linie `⚠️` cu commitul de pe disc și recomandarea `systemctl restart <folder>.service` (`build_version_text` direct, fără `boot_commit`, păstrează comportamentul istoric de a raporta commitul curent de pe disc). Nu apelează LLM și nu face rețea, nu afișează căi complete sau `.env`, respectă cooldown-ul (ca `!help`) și e testabilă cu `root_dir` injectabil / `subprocess.run` sau `_git_describe` mockuit. |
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
| `TASK_PROVIDERS` | `.env` | Listă opțională separată prin virgule (`opencode,kilo,agy`) care setează ordinea și activarea providerilor pentru `!task` și `!github` (#110, #111, #224; `!github` garantează `agy` ca fallback final); numele necunoscute se ignoră, iar lista goală/invalidă revine la default. |
| `MAX_INPUT_CHARS` | `providers/groq.env` (global, pentru `dispatch_message`) | Trunchierea inputului înainte de provider, cu avertisment pe Discord. `MAX_INPUT_CHARS` din `providers/openrouter.env` limitează separat cererea către OpenRouter (#85). |
| `MAX_OUTPUT_TOKENS` | `providers/groq.env` / `providers/openrouter.env` | Tokeni maximi ceruți fiecărui provider; validat de `tests/check_config.py` (minim `1`, avertisment peste `8192`, #139). |
| `TIMEOUT_SECONDS` | `providers/groq.env` (global, pentru `ResourceLimits` / `!check`) | Timeout de referință al gărzilor; la expirare se trimite mesaj controlat. `TIMEOUT_SECONDS` din `providers/openrouter.env` setează timeout-ul clientului HTTP OpenRouter (#85). |
| `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | `providers/openrouter.env` | Primul provider încercat de `!check` și de mesaje; la eroare se face fallback la Groq. |
| `GROQ_API_KEY`, `GROQ_MODEL` | `providers/groq.env` | Provider de fallback; `!check` îl folosește dacă OpenRouter nu răspunde. |
| `DISCORD_CHANNEL_ID`, `DISCORD_USER_ID` | `.env` | Allowlist-ul din `security/allowlist.py` filtrează mesajele **înainte** să ajungă la comenzi. |

Defaulturile și limitele sunt definite într-un singur loc: `security/config.py` (shared cu `tests/check_config.py`).

## Cum se configurează / cum se activează o comandă

**Nu există auto-discovery**: un fișier `.py` pus în `commands/` nu devine automat o comandă activă. Trebuie înregistrat explicit în `build_command_registry()` din `discord-agent.py`:

```python
# discord-agent.py → build_command_registry()
from commands import check as check_cmd
from commands import github as github_cmd
from commands import help as help_cmd
from commands import task as task_cmd
from commands import update_llms as update_llms_cmd
from commands import heal as heal_cmd
from commands import version as version_cmd

help_cmd.register(registry, role_text, secrets=secrets, cooldown=cooldown)
check_cmd.register(
    registry,
    provider_calls={"openrouter": openrouter_generate, "groq": groq_generate},
    cooldown=cooldown,
    cooldown_seconds=limits.cooldown_seconds,
    max_input_chars=limits.max_input_chars,
    secrets=secrets,
    logger=logger,
)
task_cmd.register(registry, role_text=role_text, cooldown=cooldown, limits=limits, secrets=secrets, logger=logger)
github_cmd.register(registry, role_text=role_text, cooldown=cooldown, limits=limits, secrets=secrets, logger=logger)
update_llms_cmd.register(registry, cooldown=cooldown, limits=limits, secrets=secrets, logger=logger)
version_cmd.register(registry, cooldown=cooldown)
# limit_registry este instanța comună CliLimitRegistry creată în build_command_registry (partajată cu !task și !github)
heal_cmd.register(registry, cooldown=cooldown, limits=limits, secrets=secrets, logger=logger, limit_registry=limit_registry)
# aici se adaugă și comanda nouă: my_cmd.register(registry, ...)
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
1. Numele se potrivește după prefixul `!` (`command_content.startswith("!")` în `AgentHandler.on_message`), după ce botul a eliminat propriile mențiuni `<@ID>` / `<@!ID>` și spațiile de la capete (#203). Deci funcționează atât `!comandă`, cât și `@bot !comandă`.
2. Handlerul e `async` și primește `command_content` (textul comenzii curățat de propria mențiune a botului, ex. `!task <cerere>`); întoarce `str` (sau `""` dacă nu trebuie să răspundă, ex. cooldown activ).
3. **Nu** afișa erori brute, stack trace sau valori din `.env`: folosește `secrets.redact()`, `friendly_error_message()` / `safe_error_message()` din `security/`.
4. Dacă interacționezi cu un provider, trece prin `dispatch_message` pentru a nu ocoli gărzile; `!help` preia automat descrierea din `Command.description`.
5. Adaugă teste unitare în `tests/test_commands.py` (fără rețea).

## Cum se dezactivează o comandă

Scoate (sau comentează) linia `*.register(...)` din `build_command_registry()` în `discord-agent.py`. **Fișierul poate rămâne în `commands/`**: fără înregistrare în registry el nu e încărcat și nu e apelabil; la `!nume` botul răspunde `⚠️ Comandă necunoscută: !nume`. `!help` nu o mai listează.

## Extindere în alte versiuni

- Paginarea și reziliența răspunsurilor de comenzi sunt urmărite în #35.
