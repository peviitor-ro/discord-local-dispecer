# 🤖 Discord Bridge (`v0.1`)

Agent/dispecer AI ușor pentru **Raspberry Pi**, care conectează un canal privat de **Discord** cu modele LLM prin **OpenRouter** (prioritar), cu fallback automat pe **GroqCloud**. Rulează ca serviciu `systemd`, izolat per director: fiecare folder are propriile fișiere `.env`, propriul rol (`rol_agent.info`) și propria unitate de serviciu.

- **Text-only**, fără atașamente sau slash commands.
- **Allowlist strict**: răspunde unui singur utilizator, într-un singur canal, fără privilegii pe server.
- **Secrete locale**, redactate în loguri și în mesajele Discord.
- **Fallback automat**: OpenRouter → GroqCloud, cu coadă de modele free în cadrul ambilor provideri.

---

## 📦 Ce conține repository-ul

Toate fișierele de aplicație vin **direct din repo** (`discord-agent.py`, `commands/`, `providers/`, `security/`, `deploy/`); `install.sh` **nu** generează un stub și **nu** suprascrie codul sau fișierele locale deja completate.

| Cale | Rol |
| --- | --- |
| `install.sh` | Installer / configurare ghidată / upgrade / switch de versiune. |
| `discord-agent.py` | Punct de intrare Discord (`AgentHandler`, `build_client`, `build_command_registry`), cu logging securizat. |
| `commands/` | `!help`, `!check`, `!task`, `!github`, `!update-llms`, `!version` și dispecerul de mesaje (`dispatch.py`). Vezi [`commands/README.md`](commands/README.md). |
| `tools/` | Tool-uri GitHub (`tools/github.py`: issue/comment/commit+push/PR prin `gh`/`git`, fără shell) pentru agenții CLI (#107). |
| `providers/` | Provideri async OpenRouter și Groq, lanțul de fallback și șabloane `*.env.example`. Vezi [`providers/README.md`](providers/README.md). |
| `security/` | Allowlist, redactare secrete, limite și gărzi de resurse, parsare configurare. |
| `tests/` | Validatorul `check_config.py` + suita unitară (`test_*.py`, fără rețea/secrete reale). |
| `deploy/discord-local-dispecer.service.example` | Șablon unitate `systemd`. |
| `.env.example`, `providers/*.env.example` | Șabloane de configurare (`install.sh` creează din ele fișierele `.env` locale dacă lipsesc). |
| `rol_agent.info` (local, generat de `install.sh`) | Rolul personal al agentului (system prompt), creat cu `chmod 600`. **Nu e urmărit de Git** (#207), ca să nu blocheze `git pull` și să nu fie comis accidental. |

> În repo rămân doar șabloanele `*.env.example`; `.env`, `*.env`, `rol_agent.info` și `*.service` sunt ignorate de Git.

## Cerințe

- Linux / Raspberry Pi cu `systemd` (pentru rulare ca serviciu), `curl` și `uv` (installerul le instalează dacă lipsesc);
- Python ≥ 3.11 (gestionat de `uv`);
- acces la rețea către Discord, `https://openrouter.ai/` și/sau `https://api.groq.com/`;
- cel puțin o cheie API de provider LLM (`OPENROUTER_API_KEY` sau `GROQ_API_KEY`).

---

## 🚀 Instalare

```bash
git clone https://github.com/peviitor-ro/discord-local-dispecer
cd discord-local-dispecer
chmod +x install.sh
./install.sh
```

`install.sh`:
* instalează `curl` și `uv` dacă lipsesc;
* creează folderele locale (`commands/`, `providers/`, `security/`, `tests/`, `deploy/`);
* verifică prezența fișierelor din repo și sincronizează șabloanele `.env.example`, `providers/groq.env.example`, `providers/openrouter.env.example` doar când lipsesc;
* creează (doar dacă lipsesc) `.env`, `providers/groq.env`, `providers/openrouter.env` și `rol_agent.info` și aplică `chmod 600` pe toate cele patru (fără să suprascrie un rol personalizat existent);
* în **terminal real (TTY)** ghidează introducerea cheilor și a rolului, fără să afișeze secretele:
  1. `DISCORD_TOKEN`, 2. `DISCORD_CHANNEL_ID`, 3. `DISCORD_USER_ID`,
  4. `GROQ_API_KEY`, 5. `OPENROUTER_API_KEY` (ENTER = sari), 6. `COOLDOWN_SECONDS`,
  7. rolul agentului (ENTER = păstrează implicitul);
* generează `deploy/<nume-folder>.service` cu permisiuni `0644` (unitatea nu conține secrete; `deploy/` primește `0755`, iar `.env` / `providers/*.env` / `rol_agent.info` rămân `0600`), validează configurarea (`tests/check_config.py`), rulează testele unitare și pornește serviciul `systemd` cu `sudo install -m 644` (cere `sudo`). La `--upgrade`, unitatea din `/etc/systemd/system/` primește tot `0644`, reparând automat instalările vechi în care era `0600` (#208).

> ⚠️ **Nu rula `./install.sh` printr-un agent/LLM sau în CI pentru a introduce chei**: configurarea ghidată necesită TTY real, ca secretele să nu ajungă în terminal capturat, loguri sau ctx. Pentru verificări automate există `./install.sh --non-interactive` (nu cere și nu citește secrete).

### 🤖 Antigravity CLI (`agy`)

`install.sh` verifică dacă `agy` e deja instalat; dacă lipsește, îl instalează automat **local** (fără `sudo`), în `~/.local/bin`, prin installerul oficial:

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
```

`~/.local/bin` e adăugat în PATH pentru sesiunea curentă (iar installerul oficial configurează și profilul shell-ului). În `--non-interactive` instalarea automată e sărită (smoke-test determinist, fără rețea externă); o eșuare a descărcării sau a instalării nu blochează Discord Bridge.

Autentificarea **nu** se automatizează. După instalare, **într-un terminal nou, separat**:

```bash
agy --version         # verifică instalarea
agy login             # deschide browserul pentru login Google (contul Antigravity)
agy login --status    # confirmă autentificarea
gh auth login         # GitHub device flow (browser), pentru operațiuni repo / PR
```

Pe SSH fără browser, folosește `agy login --no-browser` și introdu în terminal codul afișat în browser. `agy` e fallback-ul final al lanțului OpenCode → Kilo → agy (#106, #109); acești pași sunt afișați și la finalul `install.sh`.

### 💻 Lucru cu agenți de codare CLI (OpenCode / Kilo)

`install.sh` detectează **OpenCode CLI** (`opencode`) și **Kilo CLI** (`kilo`) la fiecare rulare și le păstrează intacte dacă există deja. Dacă lipsesc, le instalează automat **local** (fără `sudo`), pe varianta slim: binar nativ standalone, **fără Node.js / npm / bun / pnpm**, fără login sau chei API (doar `curl` + `tar`):

- OpenCode: `curl -fsSL https://opencode.ai/v2/install | bash` → `~/.opencode/bin/opencode`
- Kilo: `curl -fsSL https://kilo.ai/cli/install | bash` → `~/.kilo/bin/kilo`

Ambele directoare sunt adăugate în PATH pentru sesiunea curentă (installerii oficiali configurează și profilul shell-ului). În `--non-interactive` instalarea automată e sărită (smoke-test determinist, fără rețea externă); o eșuare a descărcării sau a instalării nu blochează Discord Bridge, iar comanda manuală e afișată.

Pentru OpenCode, installerul scrie `~/.config/opencode/opencode.jsonc` cu `"model": "opencode/big-pickle"` **doar dacă** fișierul lipsește sau nu are deja un `model` (configul existent nu e suprascris). Configul Kilo (`~/.config/kilo/kilo.jsonc`) nu e atins — Kilo vine cu modelul free implicit (`kilo-auto/free`). Verificare: `opencode --version`, `kilo --version`.

### 🔐 Capabilitate `age` (#117)

`install.sh` detectează `age` + `age-keygen` și, dacă lipsesc, le instalează automat **local** (fără `sudo`) în `~/.local/bin` din tarballul oficial pinned v1.4.0 cu verificare SHA256 (`https://age-encryption.org/install` e alternativa manuală). În `--non-interactive` instalarea e sărită, iar o eșuare nu blochează Discord Bridge.

Agenții CLI au la dispoziție `python tools/age.py` (`keygen`, `pubkey`, `encrypt --recipient age1...`, `decrypt --identity <fișier> --out <fișier>`): cheile și fișierele decriptate rămân în `.age/` (gitignored, `0600`), sub rădăcina proiectului, compatibil cu `ProtectHome=read-only`; textul se citește de pe stdin, nu din argv. **Regulă: nu afișăm niciodată cheia privată, identitatea, credentialele sau plaintextul decriptat** în Discord, loguri sau mesaje de eroare (`AGE-SECRET-KEY-*` e redactat automat). Fiecare transfer își alege propriul protocol de handshake și durată de viață a cheilor per caz.

### Configurare manuală (dacă nu ai folosit promptul ghidat)

Completează valorile în fișierele locale, folosind **exact** numele de variabile de mai jos:

**`.env`**
```env
DISCORD_TOKEN=
DISCORD_CHANNEL_ID=
DISCORD_USER_ID=
COOLDOWN_SECONDS=2
# opțional: ordinea providerilor CLI pentru !task, fără a-i dezinstala (#110)
# TASK_PROVIDERS=opencode,kilo,agy
```

**`providers/openrouter.env`** (recomandat; primul provider încercat)
```env
OPENROUTER_API_KEY=
OPENROUTER_MODEL="openrouter/free"
MAX_INPUT_CHARS=8000
MAX_OUTPUT_TOKENS=4096
TIMEOUT_SECONDS=25
```

**`providers/groq.env`** (provider de fallback)
```env
GROQ_API_KEY=
GROQ_MODEL="openai/gpt-oss-120b"
MAX_INPUT_CHARS=8000
MAX_OUTPUT_TOKENS=4096
TIMEOUT_SECONDS=25
```

**`rol_agent.info`** — system promptul folosit la fiecare răspuns și afișat (redactat) de `!help`. Este un fișier **local**, ignorat de Git (`chmod 600`); îl editezi direct în folderul instanței respective. Botul îl citește **doar la pornirea procesului**, deci după ce îl modifici trebuie să repornești serviciul (`sudo systemctl restart <nume-folder>.service` sau `./install.sh --upgrade`) ca noul rol/nume să devină activ.

Atenție la permisiuni: `chmod 600 .env providers/*.env rol_agent.info`. Nu publica aceste fișiere în Git, chat, GitHub Issue sau către un LLM/AI; dacă ai partajat o cheie, **reseteaz-o imediat** în [OpenRouter](https://openrouter.ai/keys) / [Groq Console](https://console.groq.com/keys) / [Discord Developer Portal](https://discord.com/developers/applications).

Validează apoi: `uv run tests/check_config.py`. Validatorul cere **cel puțin un provider configurat**; avertizează (fără să eșueze) pentru cheia lipsă a celuilalt provider sau pentru limite omise (folosește defaulturile sigure).

---

## ☁️ Provideri LLM și fallback

Ordinea este **explicită** în `providers/fallback.py` (`PROVIDER_ORDER = ("openrouter", "groq")`), fără auto-discovery:

1. **OpenRouter** (`https://openrouter.ai/api/v1/chat/completions`) — cheia `OPENROUTER_API_KEY`, modelul implicit `openrouter/free` (router care alege automat un model gratuit disponibil). Îl poți schimba în `OPENROUTER_MODEL` cu orice ID din catalog (ex. `google/gemini-2.5-flash:free`). Pe erori retryable se parcurge coada `DEFAULT_FREE_MODELS` din `providers/openrouter.py`: `openrouter/free`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, `nvidia/nemotron-3.5-lightning:free`, `liquid/lfm-3-1.7b:free` (#102).
2. **GroqCloud** (`https://api.groq.com/openai/v1/chat/completions`) — cheia `GROQ_API_KEY`, modelul `GROQ_MODEL` (`openai/gpt-oss-120b`), apoi coada `DEFAULT_FALLBACK_MODELS` din `providers/groq.py`: `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`.

Se face fallback automat când OpenRouter nu are cheie, nu răspunde (timeout / eroare de rețea), răspunde cu `HTTP 429`, `401/403`, `408` sau `5xx`. În cadrul ambilor provideri nu se schimbă modelul pe `400/401/403` (eroare de cheie/cerere, nu de disponibilitate); `404`/`429`/`5xx`/timeout trec la următorul model din coadă. Pe Discord ajung doar mesaje sigure (`SAFE_ERROR_MESSAGES`), niciodată body-ul HTTP sau stack trace-ul.

> Modelele Groq sunt retrase periodic ([deprecieri](https://console.groq.com/docs/deprecations)); de exemplu `llama-3.3-70b-versatile` a fost dezactivat pentru conturile free/developer la 16.08.2026. Dacă vezi `HTTP 404`, actualizează `GROQ_MODEL`.

### Limite de resurse (sursa de adevăr: `security/config.py`)

| Variabilă | Fișier citit de agent | Default | Rol |
| --- | --- | --- | --- |
| `COOLDOWN_SECONDS` | `.env` | `2` | Interval minim între mesajele acceptate (ceas monotonic); mesajele din fereastră sunt ignorate fără apel API. |
| `MAX_INPUT_CHARS` | `providers/groq.env` | `8000` | Trunchierea inputului în `dispatch_message`, cu avertisment scurt pe Discord. `MAX_INPUT_CHARS` din `providers/openrouter.env` limitează separat trunchierea cererii către OpenRouter. |
| `MAX_OUTPUT_TOKENS` | `providers/groq.env` / `providers/openrouter.env` | `4096` | Numărul maxim de tokenuri cerute în răspunsul fiecărui provider. |
| `TIMEOUT_SECONDS` | `providers/groq.env` | `25` | Timeout ferm pentru garda `!check` / `ResourceLimits`; `TIMEOUT_SECONDS` din `providers/openrouter.env` setează timeout-ul clientului HTTP OpenRouter. |

Valori peste `8000` pentru `MAX_INPUT_CHARS` sau `8192` pentru `MAX_OUTPUT_TOKENS` declanșează un avertisment în validator (modelele free au fereastră de context limitată); valori invalide / sub minim sunt respinse. Pentru `HTTP 429`, `retry-after` (max 60 s) prelungește cooldown-ul de la momentul primirii răspunsului; valoarea nu e afișată pe Discord.

---

## 💬 Discord — permisiuni minime, doar pe canal

Botul **nu primește niciun privilegiu la nivel de server**. Permisiunile i se acordă **exclusiv pe canalul din `DISCORD_CHANNEL_ID`**.

1. **Invită botul fără permisiuni pe server** — în *Discord Developer Portal → OAuth2 → URL Generator*: bifezi doar scope `bot` (nu `applications.commands`), lași **toate Bot Permissions debifate** (`permissions=0`):
   ```
   https://discord.com/oauth2/authorize?client_id=<APPLICATION_ID>&scope=bot&permissions=0
   ```
   Înlocuiești `<APPLICATION_ID>` cu **Application ID**, nu ID-ul botului. Avertismentul Discord despre lipsa permisiunilor este exact ce dorim.
2. **Acordă permisiuni DOAR pe canalul permis** — click dreapta pe canal → *Edit Channel → Permissions* → adaugă rolul/membrul botului și setează doar **View Channel**, **Send Messages** și **Read Message History** pe ✅ Allow. Restul lasă neutral; nu bifa **Administrator**, **Manage Messages**, **Mention @everyone**, **Embed Links** sau **Attachments**.
3. **Activează `Message Content Intent`** — în *Developer Portal → Bot → Privileged Gateway Intents*, setează **ON**. Fără el, botul nu citește mesajele, deci nici `!help`, `!check` sau răspunsurile nu funcționează.
4. **ID-uri în `.env`** — cu *Settings → Advanced → Developer Mode ON*: click dreapta pe canal → *Copy Channel ID* (`DISCORD_CHANNEL_ID`), click dreapta pe propriul avatar → *Copy User ID* (`DISCORD_USER_ID`).

Rezultat: codul aplică allowlist strict (`security/allowlist.py`) — răspunde doar la mesajele lui `DISCORD_USER_ID` din `DISCORD_CHANNEL_ID`; restul sunt ignorate silențios. Tot în `security/allowlist.py`, filtrul de mențiuni explicite ignoră mesajele adresate altui participant (`<@OTHER_ID>`) sau unui rol (`<@&ROLE_ID>`); răspunde doar când nu există mențiuni, când e menționat botul (`@test-env`) sau la `@everyone`/`@here`.

---

## 🧩 Comenzi

Comenzile sunt înregistrate explicit în `build_command_registry()` din `discord-agent.py` (fără auto-discovery) și trec prin aceeași gardă de cooldown ca mesajele obișnuite:

| Comandă | Ce face |
| --- | --- |
| `!help` | Afișează `🤖 **Comenzi active:**` și `📋 **Rol agent:**` din `rol_agent.info` (cu redactarea eventualelor secrete din rol). |
| `!check` | Health-check real prin lanțul OpenRouter → Groq: trimite `ping`, afișează `🔁 Ordine fallback: OpenRouter → Groq`, starea și latența fiecărui provider (`✅ OpenRouter: OK (...)`, `❌ Groq: eșec (...)`), modelul câștigător, secțiunea „Modele configurate” (modelul setat în env + status configurat/neconfigurat, fără chei), secțiunea `🛠️ CLI-uri:` (starea/cota reală pentru `gh` și `agy`, respectiv instalat/neinstalat pentru `opencode` și `kilo`), gărzile active și răspunsul de test (`pong`). La eroare afișează un mesaj sigur și prelungește cooldown-ul pe `429`. |
| `!task <cerere>` | Rulează cererea prin **OpenCode** (`opencode run --auto`, modelul `opencode/big-pickle` din `~/.config/opencode/opencode.jsonc`), cu fallback automat la **Kilo** (`kilo run --auto`) și apoi la **Antigravity CLI** (`agy -p ... --mode auto`) când unul atinge limita zilnică sau lipsește (#107, #108, #224). Toate folosesc `python tools/github.py` pentru acțiuni GitHub și trec prin aceleași gărzi (`dispatch_message`): cooldown, trunchiere, redactare, paginare. Dacă toți providerii ating limita, se afișează mesajul de rate-limit. Limitele CLI sunt reținute între comenzi și reporniri (vezi paragraful despre limite CLI de mai jos, #214). |
| `!github <cerere>` | Dispecerează acțiuni GitHub (clone/editare/commit/push/PR) prin providerii configurați din `TASK_PROVIDERS` (OpenCode → Kilo), cu fallback final la **Antigravity CLI** (`agy -p ... --mode auto`) la limită zilnică sau CLI lipsă (#111). Folosește instrucțiunile tool-urilor din `tools/github.py` și trece prin aceleași gărzi (`dispatch_message`): cooldown, trunchiere, redactare, paginare. Respinge și sare peste CLI-urile cu limită cunoscută activă din același registru comun cu `!task` (#214). |
| `!update-llms` | Verifică modelele configurate (`OPENROUTER_MODEL`, `GROQ_MODEL`) contra catalogului live al fiecărui provider și înlocuiește **doar** modelul deprecat cu primul model valid din coada statică, păstrând cheile API și celelalte linii din `*.env` intacte (#105). Dacă un catalog e indisponibil, nu modifică nimic. Trece prin `dispatch_message` (cooldown, trunchiere, redactare, paginare). |
| `!version` | Afișează versiunea din `pyproject.toml` și commit-ul git (`git describe --tags --always`) **capturate la pornirea procesului**, folderul și serviciul systemd (`<folder>.service`, derivat ca în `install.sh`), hostname-ul, versiunea Python și ordinea de fallback LLM. Dacă între timp pe disc apare alt commit (ex. după `git pull` fără restart), primele linii rămân cele ale **procesului în execuție**, iar o linie `⚠️` separată arată commitul de pe disc și recomandă `systemctl restart <serviciu>` (#256). **Nu apelează LLM și nu face cereri de rețea** — util când rulezi mai multe instanțe din foldere diferite sau pe mai multe Raspberry Pi (fiecare instanță permisă răspunde cu build-ul ei). Respectă cooldown-ul (#202). |
| `!heal` | Analizează ultimele 50 de mesaje din canal (transcript redactat, etichetat `[USER]`/`[BRIDGE]`/`[ALTBOT]`, cu `[id=…]` Discord și data/ora locală pe linie, max 40.000 caractere) prin lanțul CLI OpenCode → Kilo → `agy` (`run_task_chain`), cu registrul comun de limite CLI (`CliLimitRegistry`), prompt cu schema JSON explicită (regulă read-only pentru analizor) și `gh issue create` prin `tools/github.py` (#219, #241, #242, #257). **Creează issue-uri reale pe GitHub** (titlu `[bug] …`, label `bug`) doar pentru candidații cu `root_cause_confirmed` strict `true`, ID-uri numerice de mesaje prezente efectiv în transcript și referințe la fișiere existente din repo. **Deduplică** față de issue-urile `bug` deschise (după marcajul `<!-- bridge-heal: … -->` / suprapunerea ID-urilor de mesaje) și în cadrul aceleiași rulări și creează **maxim 3 issue-uri noi per rulare**; la final raportează mesajele analizate, candidații confirmați, URL-urile create și câte candidate nu s-au creat (duplicate sau peste limită). Respectă cooldown-ul (`cooldown.allow()`); la 429 sau eroare întoarce doar mesaje sigure, iar erorile din log sunt redactate (#242). Necesită CLI-urile autentificate și `gh auth login`; rulează intenționat, fiindcă deschide issue-uri reale în repo. |

Ordinea și activarea providerilor CLI se configurează opțional în `.env` prin `TASK_PROVIDERS=opencode,kilo,agy` (#110, #224) și se aplică atât lui `!task`, cât și lui `!github` (care garantează `agy` ca fallback final): de exemplu `TASK_PROVIDERS=opencode` dezactivează fallback-ul la Kilo și `agy` fără a le dezinstala, iar `TASK_PROVIDERS=kilo,opencode` inversează ordinea. Numele necunoscute sunt ignorate; dacă nu rămâne niciun provider valid, se folosește defaultul `opencode,kilo,agy`.

**Reținerea limitelor CLI între comenzi și reporniri (#214):** când un CLI din lanț (`opencode`, `kilo`, `agy`) răspunde cu limită (`HTTP 429` / marcaje de limită), botul nu uită imediat — salvează limita într-un registru comun pentru `!task`, `!github` și `!heal`, păstrat în memorie și scris atomic în `.opencode-data/cli-limits.json` (permisiuni `0600`, folder gitignored, sub `ReadWritePaths` din unit-ul systemd). La următoarele comenzi, CLI-urile încă în fereastra de limită **sunt sărite direct în lanț** (nu mai consumă apeluri eșuate), trecând imediat la următorul CLI disponibil. Fereastra de skip folosește `retry-after` / durata explicită dată de provider (plafonată la 24h) sau, dacă providerul nu comunică ora de reset (ex. mesajul `Free usage limit reached` al OpenCode), un backoff implicit limitat de **15 minute** după care CLI-ul este reîncercat ca sondă reală. Un răspuns reușit al unui CLI șterge imediat marcajul de limită pentru același CLI. Backoff-ul CLI este independent de `COOLDOWN_SECONDS` al botului — un limit pe OpenCode nu blochează comenzile Discord sau conversația cu providerii HTTP. Poți reseta manual registrul ștergând `.opencode-data/cli-limits.json` și repornind serviciul.

OpenCode, Kilo și `agy` pot apela `python tools/github.py` pentru `issue-create`, `issue-comment`, `commit-push`, `pr-create`, `repo-clone` (clonează un repo într-un subfolder al proiectului) și `repo-create` (doar la cerere explicită), iar pentru operațiile în repo-ul clonat se folosește `--cwd <subfolder>` (limitat la subfoldere existente ale proiectului, #126); pot apela și `python tools/age.py` pentru mesaje securizate (doar la cerere explicită). Comenzile folosesc `gh`/`git`/`age` cu argv validat, fără shell și cu ieșire redactată. Acceptă autentificarea `gh auth login` (device flow) din pașii de mai sus; cache-ul OpenCode/Kilo rămâne în folderul proiectului (`.opencode-cache/`, `.opencode-data/`), compatibil cu `ProtectHome=read-only`.

Comenzile pot fi scrise direct (`!check`) sau prefixate cu mențiunea botului (`@bot !check`, util când în canal sunt mai mulți boți și vrei să răspundă doar instanța menționată). Botul elimină propriile mențiuni (`<@ID>` / `<@!ID>`) și spațiile de la capete înainte de a recunoaște comanda, apoi transmite handlerului textul curat al comenzii. Orice comandă necunoscută (cu sau fără mențiunea botului) primește `⚠️ Comandă necunoscută: !<nume>. Folosește !help.`. Mesajele goale cu atașamente primesc un avertisment text-only.

---

## 🛡️ Securitate și gărzi

- **Allowlist strict**: canal + utilizator verificați înainte de orice procesare; fără privilegii pe server.
- **Cooldown monotonic** (`Cooldown` în `security/resource_guards.py`): imun la ajustările de ceas NTP de pe Raspberry Pi; extensia pe `429` pornește de la primirea răspunsului.
- **Trunchiere input** la `MAX_INPUT_CHARS`, cu notificare pe Discord.
- **Timeout ferm** pe clientul HTTP `httpx.AsyncClient` (client partajat pentru connection pooling, închis la oprirea agentului).
- **Redactare secrete** (`security/redaction.py`): `SecretRegistry` încarcă valorile exacte din `.env`, `providers/groq.env`, `providers/openrouter.env`, iar filtrul global de logging acoperă `msg`, `args`, traceback-uri și handler-e adăugate ulterior de librării terțe. Pattern-uri statice pentru tokeni Discord, `gsk_...` și `sk-or-v1-...`. Valorile nu ajung niciodată în argv-ul proceselor copii și sunt șterse la ieșirea din `install.sh`.
- **Răspunsuri sigure**: doar `SAFE_ERROR_MESSAGES`; răspunsul LLM trece prin `secrets.redact()` și este împărțit în max. 3 bucăți de ≤ 1900 caractere (`split_for_discord`), fără mențiuni (`allowed_mentions=none()`).
- **Unitate `systemd` hardened**: `NoNewPrivileges=true`, `ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp=true`, `ReadWritePaths=<folder proiect>`, `ExecStartPre` rulează validatorul înainte de pornirea agentului.

---

## ⬆️ Upgrade, reconfigurare și versiuni

### Upgrade la `v0.1` (fără pierderea cheilor)

Procedura de upgrade este identică pentru orice versiune anterioară (ex. `v0.0.2` sau `v0.0.3`): cheile din `.env` și `providers/*.env` sunt păstrate.

**Ordinea contează (#210):** `./install.sh --upgrade` **nu descarcă cod de pe GitHub și nu face `git pull`** — configurează și repornește serviciul cu fișierele aflate **deja pe disc în folderul curent**. La final, installerul afișează explicit branch-ul și commit-ul Git cu care a repornit serviciul și reamintește că pentru cod nou trebuie făcut `git pull`.

### 1. Dacă `git switch main` și `git pull` nu dau erori (instalare curată)

```bash
git switch main
git pull --ff-only
chmod +x install.sh
./install.sh --upgrade
```

### 2. Dacă `git switch main` sau `git pull` e blocat pe instalări vechi (`rol_agent.info` / șablon `.service.example`)

Pe instalările făcute înainte de `v0.1` (ex. `v0.0.3`, branch-uri vechi de lucru sau `main` anterior fixurilor #207 / #206), `git switch main` sau `git pull` poate eșua cu `Your local changes ... would be overwritten` sau `The following untracked working tree files would be overwritten by checkout` din două cauze independente:
* **`rol_agent.info` era urmărit de Git** (#207): din `v0.1` este fișier local, ignorat de Git. Pe `main` actualizat, Git îl scoate din index; dacă l-ai personalizat (ex. rolul `dummy-01`), `git` refuză operația ca să nu-ți piardă modificarea locală.
* **`deploy/discord-local-dispecer.service.example` există local ca fișier `untracked`** (#206): installerul vechi îl genera pe disc (sub `umask 077`, cu permisiuni `0600`), dar din `main` este **fișier versionat în repo**. Git refuză să suprascrie fișierul local `untracked` la `switch` / `pull` / `checkout`. (Fișierul tău de unitate locală `deploy/<serviciu>.service` este ignorat de `.gitignore` prin `*.service` și **nu** cauzează eroarea, dar este oricum neatins de blocul de mai jos.)

**Nu rula separat** `git switch main` / `git pull` și apoi blocul de mai jos (primul ar eșua din cauza celuilalt fișier). Rulează **doar acest bloc unificat** din folderul instalării tale (ex. `cd ~/discord-bridge`): mută temporar în backup-uri `mktemp` atât `rol_agent.info`, cât și `deploy/discord-local-dispecer.service.example` (strict dacă este `untracked`, verificat cu `git ls-files --error-unmatch`), apoi face singur `git switch main` și `git pull --ff-only`, îți restaurează rolul personalizat și lasă șablonul oficial adus din repo. Dacă `git switch` sau `git pull` eșuează din orice alt motiv, îți readuce înapoi pe disc ambele fișiere originale:

```bash
ROLE_BACKUP="$(mktemp "${TMPDIR:-/tmp}/rol_agent.XXXXXX")"
TPL_BACKUP="$(mktemp "${TMPDIR:-/tmp}/svc_tpl.XXXXXX")"
TPL_MOVED=0
[ ! -f rol_agent.info ] || mv rol_agent.info "$ROLE_BACKUP"
if [ -f deploy/discord-local-dispecer.service.example ] && ! git ls-files --error-unmatch deploy/discord-local-dispecer.service.example >/dev/null 2>&1; then
    mv deploy/discord-local-dispecer.service.example "$TPL_BACKUP"
    TPL_MOVED=1
fi
if git switch main && git pull --ff-only; then
    UPDATE_OK=1
else
    echo "❌ git switch main / git pull a eșuat. Fișierele locale sunt restaurate; rezolvă eroarea de mai sus și reîncearcă blocul." >&2
    UPDATE_OK=0
fi
[ -f rol_agent.info ] || [ ! -s "$ROLE_BACKUP" ] || cp -p "$ROLE_BACKUP" rol_agent.info
[ "$TPL_MOVED" -eq 0 ] || [ -f deploy/discord-local-dispecer.service.example ] || cp -p "$TPL_BACKUP" deploy/discord-local-dispecer.service.example
[ ! -f rol_agent.info ] || chmod 600 rol_agent.info
rm -f "$ROLE_BACKUP" "$TPL_BACKUP"
[ "$UPDATE_OK" -eq 1 ]
```

Blocul exact este rulat și verificat de testele automate (`tests/test_install_script.py`) pe repo-uri Git simulate: cu `rol_agent.info` personalizat, cu șablon `.service.example` `untracked` de pe branch vechi, cu ambele probleme simultan și cu eșec forțat al `git switch` / `git pull` (verificând că ambele fișiere locale revin intacte și că backup-urile temporare sunt șterse). Dacă vezi mesajul `❌ git switch main / git pull a eșuat`, codul **nu** s-a actualizat — rezolvă eroarea afișată de Git și re-rulează blocul.

După ce blocul a terminat fără eroare (sau după blocul simplu de la punctul 1), rulează:

```bash
chmod +x install.sh
./install.sh --upgrade
```

`--upgrade` (necesită TTY real):
* **nu descarcă cod nou de pe GitHub** (nu conține `git fetch`, `git switch` sau `git pull`); lucrează exclusiv cu fișierele deja prezente în folderul curent și afișează la final branch-ul și commit-ul Git repornit;
* **păstrează intacte** `.env`, `providers/groq.env` și `rol_agent.info` (token Discord, ID-uri, `GROQ_API_KEY`, `GROQ_MODEL`, cooldown, rol personalizat);
* creează **fișierele de configurare lipsă** (`providers/openrouter.env` dacă lipsește etc.) fără să le suprascrie pe cele existente și regenerează unit-ul local `deploy/<nume>.service` din șablon (cu permisiuni `0644`);
* **întreabă doar `OPENROUTER_API_KEY`** (fără s-o afișeze); ENTER o lasă goală, iar botul continuă să folosească Groq;
* revalidează configurarea, rulează testele unitare și reinstalează unitatea `systemd` cu `sudo install -m 644`; dacă serviciul era deja pornit, îl repornește cu `sudo systemctl restart <nume-serviciu>`.

Notă istorică de compatibilitate: o instalare mai veche (ex. `v0.0.2`) cu doar `GROQ_API_KEY` rămâne validă (validatorul cere cel puțin un provider). Nu folosi `--version` pentru upgrade: acela e **distructiv**.

### Reconfigurare (`--renew`)

`./install.sh --renew` (alias `--reconfigure`, TTY real) reîntreabă toate valorile, inclusiv rolul agentului; ENTER la orice pas păstrează valoarea veche, neafișată. Folosește-l pentru a adăuga/înlocui ulterior `OPENROUTER_API_KEY` sau pentru a schimba rolul.

### Schimbarea versiunii (`--version`, distructiv)

```bash
./install.sh --version=v0.1 --yes     # sau cu spațiu: ./install.sh --version v0.1 --yes (tag vX.Y[.Z] | latest)
```

⚠️ **Clean slate**: șterge **tot** din folderul proiectului (inclusiv `.env`, `providers/*.env`, `rol_agent.info`), păstrând doar `.git`, apoi aplică sursa țintei și rulează installerul acelei versiuni. În TTY se cere confirmarea `🔐 Sigur? [y/N]`; `--yes` confirmă automat. `./install.sh` și `--renew` / `--upgrade` **nu** schimbă versiunea instalată.

Reguli de combinare a flag-urilor cu `--version` (#185):
* `--version` este **incompatibil cu `--renew` și `--upgrade` chiar și cu `--yes`** (clean slate-ul șterge configurarea pe care acele moduri ar păstra-o/reconfigura-o).
* `--version --non-interactive` este permis **doar împreună cu `--yes`**, iar installerul versiunii țintă rulează tot cu `--non-interactive` (nu pornește wizard-ul interactiv, nici în TTY).

---

## ⚙️ systemd

Numele unității este **numele folderului proiectului** (ex. pentru `discord-local-dispecer`: `discord-local-dispecer.service`), generat în `deploy/`:

```bash
sudo systemctl status discord-local-dispecer
sudo journalctl -u discord-local-dispecer -f
sudo systemctl restart discord-local-dispecer
```

Dacă pornirea automată din installer a eșuat (lipsă `sudo`/`systemd`), instalează manual:

```bash
sudo install -m 644 deploy/discord-local-dispecer.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now discord-local-dispecer
```

### Dezinstalare

```bash
sudo systemctl disable --now discord-local-dispecer
sudo rm -f /etc/systemd/system/discord-local-dispecer.service
sudo systemctl daemon-reload
```

Înainte de a șterge folderul proiectului, salvează `.env`, `providers/*.env` și `rol_agent.info` dacă vrei să păstrezi configurarea.

---

## 🧯 Troubleshooting

| Simptom | Cauză probabilă | Remediere |
| --- | --- | --- |
| `❌ CONFIGURARE INCOMPLETĂ` la instalare / pornire | Lipsesc `DISCORD_TOKEN`, ID-urile sau **ambele** chei de provider; ori un număr invalid în limite. | Completează fișierele din secțiunea *Configurare manuală*, apoi `uv run tests/check_config.py`. Valorile invalide nu sunt afișate în eroare. |
| Botul nu răspunde deloc | `Message Content Intent` oprit, permisiuni *View/Send Messages* lipsă pe canal, sau ID canal/user greșite. | Verifică setările Discord din secțiunea dedicată și `DISCORD_CHANNEL_ID` / `DISCORD_USER_ID`; caută erori în `journalctl -u <serviciu> -f`. |
| `⚠️ Limita de cereri a fost atinsă. Încearcă din nou în câteva secunde.` | HTTP 429 pe OpenRouter și pe toate modelele Groq (cotă gratuită). | Așteaptă backoff-ul aplicat automat din `retry-after`; verifică soldul/cota în consola providerului sau adaugă cheia celuilalt provider. |
| `⚠️ Cererea a expirat. Încearcă din nou în câteva secunde.` | Timeout HTTP (`TIMEOUT_SECONDS`) sau rețea lentă. | Crește ușor `TIMEOUT_SECONDS` (minim acceptat în `security/config.py`), verifică accesul la rețea, apoi `sudo systemctl restart <serviciu>`. |
| Răspunsuri doar de la Groq | `OPENROUTER_API_KEY` lipsă/goală sau OpenRouter returnează eroare (fallback automat). | Verifică `providers/openrouter.env` și logurile; rulează `!check` pentru a vedea providerul care răspunde efectiv. |
| `HTTP 404` de la Groq | Modelul din `GROQ_MODEL` a fost retras. | Setează `GROQ_MODEL="openai/gpt-oss-120b"` (vezi [deprecieri](https://console.groq.com/docs/deprecations)). |
| Testele installerului eșuează după editări locale | Fișiere din repo modificate fără sincronizarea șabloanelor / validatorului. | Restaurează fișierele tracked (`git status`) și rulează `uv run python -m unittest discover -s tests -p 'test_*.py'`. |
| `❌ --upgrade necesită un terminal real (TTY)` | Comanda a fost rulată printr-un agent/script/CI. | Ruleaz-o direct într-un terminal pe Raspberry Pi (Alt+F2 / SSH cu TTY). |

---

## 🚧 Limite cunoscute

- **Text-only**: atașamentele, imaginile și comenzile slash nu sunt procesate.
- **Un singur canal + un singur utilizator** per instanță (`DISCORD_CHANNEL_ID`, `DISCORD_USER_ID`); pentru mai multe canale, rulează instanțe izolate în foldere separate, cu unități `systemd` distincte.
- **Cotele gratuite** ale OpenRouter și Groq se pot epuiza; fallback-ul reduce întreruperile, dar nu le elimină.
- **Linux / systemd** (installerul folosește `sudo apt-get`, `uv` și `systemctl`); nu e testat pe Windows/macOS.

---

## ✅ Release checklist (`v0.1`)

1. Toate configurațiile și șabloanele sincronizate: `.env.example`, `providers/*.env.example`, `tests/check_config.py`, `install.sh`, `security/*`, `providers/*`, `README.md` (regulă în [`AGENTS.md`](AGENTS.md)).
2. `bash -n install.sh` fără erori.
3. `uv run python -m unittest discover -s tests -p 'test_*.py'` — toate testele PASS.
4. Smoke în copie temporară: `./install.sh --non-interactive`; verifică și `--upgrade` pe o copie cu configurare dintr-un release anterior (ex. `v0.0.3`, cheile păstrate, doar `OPENROUTER_API_KEY` cerut).
5. CI verde (`.github/workflows/ci.yml`: syntax, unittest, smoke).
6. Smoke pe Raspberry Pi: `git pull && ./install.sh --upgrade`, `!help`, `!check` (confirmă providerul/modelul), mesaj normal, `journalctl -u <serviciu>` fără secrete. Rezultatele testelor manuale reale se trec în `docs/TestResults.html` (fără tokenuri sau chei API).
7. Tag-ul versiunii (`vX.Y` sau `vX.Y.Z`, ex. `v0.1` — deja publicat; următorul milestone este `v0.1.1`) pe `main`, după merge-ul PR-urilor și după validarea manuală; verifică `git tag` și `gh release`.

---

## 📄 Licență

Distribuit sub licența **MIT**. Vezi fișierul `LICENSE`.
