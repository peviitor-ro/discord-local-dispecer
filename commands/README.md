# 🧩 `commands/` — comenzi și dispecer de mesaje

Pachetul `commands/` conține logica de **interpretare, verificare și distribuire** a mesajelor agentului, separată de `discord.py`. Tot ce e aici e Python pur (cu injectare de dependențe), deci poate fi testat unitar **fără rețea și fără un client Discord real**.

## Ce conține

| Fișier | Rol |
| --- | --- |
| `dispatch.py` | `dispatch_message()`: aplică cooldown-ul, trunchierea la `MAX_INPUT_CHARS`, apelează providerul injectat, redactează răspunsul, îl împarte în bucăți sigure pentru Discord (`split_for_discord`, max 1900 caractere / 3 chunk-uri) și traduce erorile în mesaje sigure (`SAFE_ERROR_MESSAGES`). La HTTP 429 returnează `cooldown_extend` din `retry-after`. |
| `registry.py` | `Command` (nume, handler async, descriere) și `CommandRegistry` (`register`, `get`, `list_names`, `list_descriptions`). Comenzile sunt identify după prefixul `!`. |
| `help.py` | `register_help()`: comanda `!help` — listează comenzile active și rolul agentului din `rol_agent.info`, cu redactarea secretelor. |
| `check.py` | `register_check()`: comanda `!check` — health-check real către Groq (trimite `ping`, afișează `✅ Conexiune Groq: OK`, latență, model, gărzi active și răspuns de test). |
| `__init__.py` | Marchează pachetul Python. |

> Notă: `!check` duplică încă o parte din gărzile din `dispatch_message` (cooldown/trunchiere/redacție) — refactorizarea prin `dispatch_message` e urmărită în issue-ul #37 (v0.0.3).

## La ce e bun

- **Separare de transport**: `discord-agent.py` se ocupă doar de Discord (`on_message`, `typing`, `allowed_mentions=none()`), iar aici rămâne logica pură, testabilă.
- **Gărzi într-un singur loc**: orice mesaj care trece prin `dispatch_message` primește aceleași protecții (anti-spam, limită de input, redacție, paginare, mesaje de eroare sigure) — nu se pot ocoli prin comenzi noi.
- **Extensibil fără a modifica handlerul Discord**: comenzile se adaugă în registry, iar `!help` le afișează automat descrierile.

## Setări care influențează `commands/`

| Setare | Fișier | Cum afectează |
| --- | --- | --- |
| `COOLDOWN_SECONDS` | `.env` | Interval minim între mesaje (`Cooldown`); `dispatch_message` și `!check` ignoră mesajele din fereastră. |
| `MAX_INPUT_CHARS` | `providers/groq.env` | Trunchierea inputului înainte de provider, cu avertisment pe Discord. |
| `TIMEOUT_SECONDS` | `providers/groq.env` | Timeout ferm al apelului HTTP; la expirare se trimite mesaj controlat. |
| `GROQ_API_KEY`, `GROQ_MODEL` | `providers/groq.env` | Folosite de `!check` pentru health-check-ul real. |
| `DISCORD_CHANNEL_ID`, `DISCORD_USER_ID` | `.env` | Allowlist-ul din `security/allowlist.py` filtrează mesajele **înainte** să ajungă la comenzi. |

Defaulturile și limitele sunt definite într-un singur loc: `security/config.py` (shared cu `tests/check_config.py`).

## Cum se configurează / cum se activează o comandă

**Nu există auto-discovery**: un fișier `.py` pus în `commands/` nu devine automat o comandă activă. Trebuie înregistrat explicit în `build_command_registry()` din `discord-agent.py`:

```python
# discord-agent.py → build_command_registry()
register_help(registry, role_text, secrets=secrets)
register_check(registry, cooldown=cooldown, ...)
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

- Trecererea `!check` prin `dispatch_message` (#37) elimină duplicarea gărzilor.
- Paginarea și reziliența răspunsurilor de comenzi sunt urmărite în #35.
EOF