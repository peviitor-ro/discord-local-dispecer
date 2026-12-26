# AGENTS.md — reguli de lucru pentru acest repo

## Principiu: Keep it Simple!

- **Se implementează doar dacă este absolut necesar și dacă în prezentul context mai are sens.**
- Vrem **cât mai puține fișiere și cât mai puțin cod**: înainte de a adăuga un fișier, o funcție sau o dependență, verifică dacă problema e reală și dacă se poate rezolva în codul existent.
- Refactoarele pur „de curățenie”, fără impact funcțional, nu sunt prioritate; analizează întâi dacă issue-ul mai e valabil și merită implementat.

## Flux de lucru pe branch-uri

- Lucrăm **doar pe branch-uri**, nu direct pe `main`.
- **Fiecare feature se face pe branch-ul lui.**
- **Fiecare issue se repară pe branch-ul lui.**
- Nu amestecăm în același branch schimbări nelegate de feature/issue (inclusiv actualizări de documentație sau reguli: branch dedicat).
- `main` se actualizează doar prin merge de PR; nu facem push direct pe `main`.

## Convenții de denumire

- Feature: `feat/<descriere-scurta>` sau `feat/issue-<nr>-<descriere-scurta>`
- Fix / issue: `fix/<descriere-scurta>` sau `fix/issue-<nr>-<descriere-scurta>`
- Docs / reguli: `docs/<descriere-scurta>`
- Folosește numărul issue-ului în numele branch-ului când există un issue (ex.: `feat/issue-1-strict-allowlist`).

## Practici recomandate

- Înainte de lucru: `git fetch origin --prune`, apoi pornește de pe `origin/main` actualizat și creează un branch dedicat (`git switch -c <nume> origin/main`).
- Commit-uri mici, clare, legate de același scope.
- Rulează testele relevante înainte de push/PR: `uv run python -m unittest discover -s tests -p 'test_*.py'`.
- Nu comite secrete (`.env`, `providers/groq.env`, token-uri, chei API). Folosește doar `*.env.example`.
- Când deschizi PR, menționează issue-ul (`Closes #<nr>` când e cazul) și verificați că diff-ul conține doar fișierele din scope-ul acelui issue.
- **Sincronizare după merge-uri altor PR-uri:** dacă `main` a avansat între timp, fă `git rebase origin/main` pe branch-ul tău, rezolvă duplicatele/conflictele, apoi `git push --force-with-lease` (niciodată `--force` simplu) și reverifică `gh pr view <nr> --json mergeable,mergeStateStatus`.
- **Sursă de adevăr unică:** fișierele din repo (`.env.example`, `providers/groq.env.example`, `tests/check_config.py`, `security/*`, `providers/*`) sunt sursa de adevăr; `install.sh` nu le suprascrie pe cele existente, ci le generează doar când lipsesc. Când modifici configurare sau reguli de securitate, sincronizează `install.sh`, `README.md` și adaugă test anti-drift.
- Când atingi `install.sh` sau configurarea: verifică `bash -n install.sh` și fă un dry-run într-o copie temporară (`./install.sh --non-interactive`), fără a rula installerul direct pe directorul de lucru cu configure interactiv.
