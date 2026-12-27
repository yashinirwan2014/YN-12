# YN-12 API

This is the server-side API for the separate YN-12 website. It serves the static website from the same origin and keeps account credentials and provider secrets on the server.

The existing Streamlit app remains independent and unchanged.

## Run locally

```bash
python -m pip install -r api/requirements.txt
uvicorn api.main:app --reload
```

The health check is available at `/api/health`. The website is served at `/`.

## Server environment

Required for account and vault operations:

- `APPS_SCRIPT_URL` — the existing Google Apps Script web-app URL.
- `DRIVE_SECRET` — the existing Drive vault secret.
- `YN12_SESSION_SECRET` — a random secret of at least 32 characters in production.
- `YN12_ENV=production` — enables secure-only session cookies and production startup checks.

Optional signup email settings:

- `SMTP_HOST`
- `SMTP_PORT`
- `SMTP_USERNAME`
- `SMTP_PASSWORD`
- `SMTP_FROM_EMAIL`
- `SMTP_FROM_NAME`

Use the same existing vault and SMTP values that the Streamlit deployment already uses, entered as private server environment variables. Do not commit them or put them in website JavaScript/HTML.

## Current API scope

Implemented:
- Health check.
- Account signup/login/logout and current-user lookup.
- Shared PBKDF2 password verification and legacy SHA-256 hash upgrade.
- Google Drive vault load/save adapter.
- Per-user memory list/add/delete.
- Per-user saved chat list/load/save/delete, including supported image/video attachment records and Slate content.

Still to implement before website parity:
- Ollama chat and tool execution.
- File upload processing.
- Image/video generation and ComfyUI workflows.
- Past-chat search.
- Slate rendering and PDF/DOCX/Google Docs export.
- Website login/account screens and wiring all frontend controls to the API.

The API deliberately fails closed when the Drive vault is not configured or unavailable. It does not silently create an empty replacement vault.
