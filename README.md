# YN-12

YN-12 is a Streamlit-based multimodal AI assistant. It combines an Ollama-compatible chat endpoint, Cloudflare FLUX image generation, a public Hugging Face Wan 2.2 video Space, saved chats and memory, PDF reading, web research, and the YN-12 Slate workspace.

## Hosted Streamlit setup

The public app runs on Streamlit Community Cloud. Configure secrets in App → Settings → Secrets. Never commit real credentials to GitHub.

~~~toml
OLLAMA_BASE_URL = "https://your-secure-ollama-endpoint.example"
OLLAMA_API_KEY = ""

CF_ACCOUNT_ID = "your-cloudflare-account-id"
CF_API_TOKEN = "your-cloudflare-workers-ai-token"

hf_video_space = "zerogpu-aoti/wan2-2-fp8da-aoti-faster"
HF_TOKEN = "your-private-read-token"

APPS_SCRIPT_URL = "your-deployed-apps-script-web-app-url"
DRIVE_SECRET = "your-long-random-shared-secret"

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
SMTP_USERNAME = "your-sending-address@gmail.com"
SMTP_PASSWORD = "your-16-character-app-password"
SMTP_FROM_EMAIL = "your-sending-address@gmail.com"
SMTP_FROM_NAME = "YN-12"
~~~

**No free, always-on, high-performance hosted Ollama server is included.** For a no-paid-model-API setup, run Ollama on a computer you control and expose it only through a properly secured HTTPS endpoint/reverse proxy, or run Streamlit locally on the same computer as Ollama. A hosted Streamlit app cannot reach your personal computer at 127.0.0.1. Do not expose Ollama directly to the public internet without authentication and TLS. Free hosting tiers may sleep, limit CPU/RAM, or be unsuitable for large language models.

The app checks the configured Ollama endpoint and displays connection status in the sidebar. If OLLAMA_API_KEY is set, it is sent as a Bearer token; remote endpoints using that token must use HTTPS. An endpoint URL alone does not create or host an Ollama server.

## Local setup

1. Install Python 3.10+ and Ollama from https://ollama.com.
2. Download a compatible model:

~~~bash
ollama pull qwen3-vl:8b
~~~

3. Clone and install:

~~~bash
git clone https://github.com/yashinirwan2014/YN-12_AI_Agent.git
cd YN-12_AI_Agent
python -m venv .venv
# Windows: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run App.py
~~~

4. When Streamlit and Ollama run on the same computer, keep the Ollama URL as http://127.0.0.1:11434.

ComfyUI API workflow upload remains available for local custom media workflows. Export workflows in API format and use __PROMPT__ for the prompt placeholder and __IMAGE__ for a reference-image placeholder.

## Features

- Ollama-compatible text and vision chat with tool calling
- Cloudflare FLUX image generation
- Hugging Face Wan 2.2 image-to-video generation (public community Space; free quota and queue limits apply)
- Signup welcome email through SMTP
- Account login/logout; new passwords use salted PBKDF2-HMAC-SHA256
- Legacy SHA-256 account hashes upgrade after successful login
- Saved chats and long-term memory
- Image uploads and PDF text extraction
- Web search, Wikipedia, math and IST time tools
- YN-12 Slate with PDF/DOCX and optional Google Docs export
- Short videos (up to 8 MB per clip) stored in saved chat history

## Data and account notes

- The account database and user vault are stored together in the configured Apps Script/Google Drive vault. Protect the Apps Script deployment and shared secret. Anyone who obtains the shared secret and an endpoint that accepts it may be able to access the stored vault.
- Passwords created by this version use salted PBKDF2 hashes. Older SHA-256 hashes upgrade when the account next logs in successfully.
- Google Drive sync is optional. Without APPS_SCRIPT_URL and DRIVE_SECRET, data is only held in the active Streamlit session and may not survive a session restart. The sidebar displays sync status.
- Signup email is a welcome message, not email-address verification or password recovery.
- Keep API keys, SMTP credentials, and shared secrets out of source control.

## Tests

Run locally:

~~~bash
python -m py_compile App.py security.py
python -m unittest discover -s tests -v
~~~

GitHub Actions runs the same compile and password-helper tests on pushes and pull requests. This does not replace testing the deployed app, external Ollama connectivity, Cloudflare, Hugging Face queue, SMTP delivery, or Google Apps Script integration.
