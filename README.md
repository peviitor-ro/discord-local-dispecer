# 🤖 Discord Local Dispecer (`v0.0.1` — Bootstrap & Infrastructure)

Un agent/dispecer AI ușor pentru **Raspberry Pi**, care conectează un canal privat de **Discord** cu modele LLM prin **Groq**. Rulează ca serviciu `systemd`, izolat per director (fiecare folder are propriile fișiere `.env` și propria unitate de serviciu).

## 📦 Ce conține acest repository (bootstrap)

În `v0.0.1`, repository-ul conține doar bootstrap-ul minim:
* `install.sh` — scriptul de instalare/generare a structurii proiectului.
* `README.md` — documentația de instalare și utilizare.
* `LICENSE` — licența MIT.

## 🛠️ Ce face `install.sh`

Rularea `./install.sh` pregătește local arhitectura proiectului **fără să suprascrie** fișierele locale deja completate (`.env`, `providers/groq.env`, `rol_agent.info`, `discord-agent.py`).

Scriptul:
* instalează `curl` și `uv` dacă lipsesc;
* creează directoarele `commands/`, `providers/`, `tests/`, `deploy/`;
* generează/actualizează șabloanele: `.gitignore`, `.env.example`, `providers/groq.env.example`, `deploy/discord-local-dispecer.service.example`;
* creează (dacă lipsesc) fișierele locale: `.env`, `providers/groq.env`, `rol_agent.info`, `discord-agent.py`;
* generează validatorul `tests/check_config.py` și unitatea `deploy/<nume-folder>.service`;
* pregătește mediul Python cu `uv` și rulează verificarea inițială de configurare.

### Structura generată local

* `commands/` — pachet pentru comenzile agentului (schelet în `v0.0.1`, pregătit pentru comenzi precum `!help`, `!check`).
* `providers/` — configurare LLM (`groq.env.example` + `groq.env` local).
* `tests/` — validator pre-pornire (`check_config.py`).
* `deploy/` — șablon și unitate `systemd` generate pentru folderul curent.
* `discord-agent.py` & `rol_agent.info` — entrypoint și rolul agentului.
* `.gitignore` & `.env.example` — protecție pentru secretele locale.

---

## 🚀 Instalare pe Raspberry Pi

```bash
git clone https://github.com/peviitor-ro/discord-local-dispecer
cd discord-local-dispecer
chmod +x install.sh
./install.sh
```

După rularea installer-ului:
1. Completează variabilele de configurare în fișierele locale (folosește **exact** numele de mai jos, deoarece codul Python le citește după aceste nume).

   **Fișier:** `.env`
   ```env
   DISCORD_TOKEN=
   DISCORD_CHANNEL_ID=
   DISCORD_USER_ID=
   COOLDOWN_SECONDS=2
   ```

   **Fișier:** `providers/groq.env`
   ```env
   GROQ_API_KEY=
   GROQ_MODEL="llama-3.3-70b-versatile"
   MAX_INPUT_CHARS=8000
   MAX_OUTPUT_TOKENS=4096
   TIMEOUT_SECONDS=25
   ```

   > Completează doar valorile tale locale în aceste fișiere. Nu le publica în Git (`.env` și `*.env` sunt ignorate; în repo rămân doar `*.env.example`).

2. Validează configurarea: `uv run tests/check_config.py`
3. Activează serviciul `systemd` folosind comenzile afișate la finalul instalării.

> Notă: până completezi configurarea, `tests/check_config.py` va raporta cheile lipsă (comportament normal).

### 🛡️ Gărzi de resurse (anti-spam & stabilitate)

| Variabilă | Fișier | Default | Rol |
| --- | --- | --- | --- |
| `COOLDOWN_SECONDS` | `.env` | `2` | Interval minim între mesajele acceptate (ceas monotonic); mesajele din această fereastră sunt ignorate, fără apel API. |
| `MAX_INPUT_CHARS` | `providers/groq.env` | `8000` | Limită de input; mesajele mai lungi sunt tăiate automat, cu avertisment scurt pe Discord. Valori peste `8000` pot depăși contextul modelelor gratuite Groq. |
| `TIMEOUT_SECONDS` | `providers/groq.env` | `25` | Timeout ferm pentru apelul HTTP către Groq; la expirare sau HTTP 429 (rate limit), botul răspunde controlat și rămâne funcțional. |

`tests/check_config.py` validează aceste valori și folosește defaulturile sigure de mai sus când lipsesc (cu avertisment). Pentru HTTP 429, timpul din header-ul `retry-after` este folosit intern pentru a prelungi cooldown-ul, fără a fi afișat pe Discord.

---

## 📄 Licență

Distribuit sub licența **MIT**. Vezi fișierul `LICENSE`.
