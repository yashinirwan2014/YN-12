# YN-12 API

FastAPI backend for the separate YN-12 website. The website is served from the same origin, so account sessions use an HttpOnly cookie and provider credentials stay on the server.

The Streamlit app is still a separate application. Its source and deployment secrets have not been changed.

## Run locally

```bash
python -m pip install -r api/requirements.txt
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

Open `http://localhost:8000`. Health check: `/api/health`.

## Server environment

Required for accounts and the existing Google Drive vault:

- `APPS_SCRIPT_URL`
- `DRIVE_SECRET`
- `YN12_SESSION_SECRET` — at least 32 random characters in production.
- `YN12_ENV=production` — enables secure-only session cookies and production startup checks.

Required for AI chat:

- `OLLAMA_BASE_URL` — a reachable Ollama-compatible HTTPS endpoint when accessed remotely.
- `OLLAMA_MODEL` — defaults to `qwen3-vl:8b`.
- `OLLAMA_API_KEY` — optional bearer token.

Image generation:

- `CF_ACCOUNT_ID`
- `CF_API_TOKEN`

Video generation:

- `HF_TOKEN` — optional for the public Space.
- `HF_VIDEO_SPACE` — defaults to `zerogpu-aoti/wan2-2-fp8da-aoti-faster`.

Signup email:

- `SMTP_HOST` (defaults to `smtp.gmail.com`)
- `SMTP_PORT` (defaults to `465`)
- `SMTP_USERNAME`
- `SMTP_PASSWORD`
- `SMTP_FROM_EMAIL`
- `SMTP_FROM_NAME` (defaults to `YN-12`)

Optional ComfyUI:

- `COMFYUI_BASE_URL` — configured on the server, never supplied by the browser. Remote connections must use HTTPS.

Copy the corresponding private values from the existing Streamlit deployment into the API service's private environment settings. Do not paste secrets into chat, commit them, or put them in website files. A Render service cannot use `127.0.0.1` to reach Ollama or ComfyUI running on your personal device.

## Website features

- Account signup, login, logout and welcome email.
- Shared Google Drive account vault, saved chats and long-term memories.
- Ollama chat with time, calculator, Wikipedia, web search, memory, past-chat, Slate, image and video tools.
- Image, PDF, text, Markdown, JSON and Python file processing.
- Cloudflare FLUX images and Hugging Face Wan 2.2 image-to-video.
- Optional ComfyUI API workflows.
- Slate Markdown/LaTeX editing, PDF and DOCX export, and Google Docs export.
- Python workspace: generated or edited code runs in a browser-only Pyodide WebAssembly iframe with a time limit; it is not executed on the API server.
- Website builder: generated HTML can be edited and previewed in a sandboxed iframe, then downloaded.

Long-running AI and ComfyUI work uses short-lived in-process background jobs so the browser can poll rather than hold one request open. Jobs are lost if the web process restarts; retry the task if that happens. The Google Drive vault remains the persistent source for account data.

## Tests

```bash
python -m pip install -r api/requirements.txt
python -m py_compile App.py security.py api/*.py
python -m unittest discover -s tests -v
node --check website/app.js
```

The API fails closed when the Google Drive vault is missing or unavailable. It does not silently create a replacement vault.
