# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| v0.1 | ✅ |
| v0.0.3 | ❌ |
| v0.0.2 | ❌ |
| v0.0.1 | ❌ |

## Reporting a Vulnerability

Please do **not** open a public issue for security vulnerabilities.

Report privately via GitHub Security Advisories:
https://github.com/peviitor-ro/discord-local-dispecer/security/advisories/new

Include:
- A description of the vulnerability
- Steps to reproduce
- Potential impact
- Suggested fix (if any)

You will receive an acknowledgment within a reasonable time. Once a fix is available, a release will be published and the reporter will be credited (unless they prefer anonymity).

## Secrets

This project handles secrets (`DISCORD_TOKEN`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`). Never commit `.env` or `providers/*.env`. Use the provided `*.env.example` templates. Secrets are redacted in logs and Discord messages by `security/redaction.py`.
