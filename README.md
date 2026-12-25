# 🤖 Discord Local Dispecer (`v0.0.1` — Bootstrap & Infrastructure)

Un agent și dispecer AI ușor pentru **Raspberry Pi** care conectează un canal privat de **Discord** cu modele LLM rapide (**Groq**), izolat complet per director și administrat nativ prin `systemd`.

## 📦 Ce generează `install.sh` (`v0.0.1`)

Rularea scriptului `./install.sh` pregătește automat întreaga arhitectură:
* `commands/` — pachet pentru comenzile agentului (schelet în `v0.0.1`, pregătit pentru comenzi precum `!help`, `!check`).
* `providers/` — configurarea și integrarea API-urilor LLM (`groq.env.example` + `groq.env`).
* `tests/` — validatorul de pre-pornire (`check_config.py`).
* `deploy/` — șablonul și unitatea `systemd` generată dinamic cu numele folderului curent.
* `discord-agent.py` & `rol_agent.info` — punctul de intrare și definirea rolului agentului.
* `.gitignore` & `.env.example` — protecție strictă pentru secretele locale.

---

## 🚀 Instalare pe Raspberry Pi

```bash
git clone https://github.com/peviitor-ro/discord-local-dispecer
cd discord-local-dispecer
chmod +x install.sh
./install.sh
```

După rularea installer-ului:
1. Completează cheile în `.env` și `providers/groq.env`.
2. Validează configurarea: `uv run tests/check_config.py`.
3. Activează serviciul `systemd` folosind comenzile afișate la finalul instalării.

---

## 📄 Licență

Distribuit sub licența **MIT**. Vezi fișierul `LICENSE`.
