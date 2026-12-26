# AGENTS.md — reguli de lucru pentru acest repo

## Flux de lucru pe branch-uri

- Lucrăm **doar pe branch-uri**, nu direct pe `main`.
- **Fiecare feature se face pe branch-ul lui.**
- **Fiecare issue se repară pe branch-ul lui.**
- Nu amestecăm în același branch schimbări nelegate de feature/issue.

## Convenții de denumire

- Feature: `feat/<descriere-scurta>` sau `feat/issue-<nr>-<descriere-scurta>`
- Fix / issue: `fix/<descriere-scurta>` sau `fix/issue-<nr>-<descriere-scurta>`
- Folosește numărul issue-ului în numele branch-ului când există un issue (ex.: `feat/issue-1-strict-allowlist`).

## Practici recomandate

- Înainte de lucru: pornește de pe branch-ul de bază actualizat (`main` / branch-ul țintă) și creează un branch dedicat.
- Commit-uri mici, clare, legate de același scope.
- Rulează testele relevante înainte de push/PR (ex.: `uv run python -m unittest discover -s tests -p 'test_*.py'`).
- Nu comite secrete (`.env`, token-uri, chei API). Folosește doar `*.env.example`.
- Când deschizi PR, menționează issue-ul (`Closes #<nr>` când e cazul).
