# YN-12

YN-12 is a personal multimodal AI assistant built with Streamlit. The language model and image/video generation run on your own computer through **Ollama** and **ComfyUI**. Gemini and hosted image-generation APIs have been removed.

## Local setup

### 1. Install Ollama and download a vision model

Install Ollama from https://ollama.com, then run:

```bash
ollama pull qwen3-vl:8b
```

Start Ollama (the desktop app normally starts the local service automatically). The default endpoint is `http://127.0.0.1:11434`.

You can use another Ollama model by changing **Ollama model** in the YN-12 sidebar. Choose a model that supports image input and tool calling for the full experience.

### 2. Install ComfyUI for local media generation

Install ComfyUI and download compatible image and video models that your computer can run. Start its local server (default: `http://127.0.0.1:8188`).

In ComfyUI:
- Build an image workflow and a video workflow.
- Export each using **Save (API Format)** / the API workflow export.
- In the positive-prompt text field, use the exact placeholder `__PROMPT__`.
- For image-to-image workflows, set the Load Image node's image field to `__IMAGE__`.
- Make the video workflow save a playable MP4 file.

Upload the two API-format JSON files in the YN-12 sidebar. The app submits them to your local ComfyUI server. The video workflow must use a genuine video-generation model/node; a sequence of repeated still images is not motion generation.

### 3. Install and run YN-12

Python 3.10+ is recommended.

```bash
git clone https://github.com/yashinirwan2014/YN-12_AI_Agent.git
cd YN-12_AI_Agent
python -m venv .venv
```

Activate the environment:

**Windows**
```powershell
.venv\\Scripts\\Activate.ps1
```

**macOS / Linux**
```bash
source .venv/bin/activate
```

Install dependencies and launch:

```bash
pip install -r requirements.txt
streamlit run App.py
```

Keep Ollama and ComfyUI running while using YN-12. If they run on another computer on your private network, change the Ollama and ComfyUI URLs in the sidebar to that computer's reachable local addresses.

## Account creation confirmation emails

YN-12 can send a confirmation/welcome email after a new account is created. Email delivery uses SMTP, so no email API subscription is required, but you must configure an SMTP mailbox that you are allowed to use.

For Streamlit Community Cloud, open your app's **Settings → Secrets** and add the following (replace the example values; never commit real credentials to GitHub):

```toml
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
SMTP_USERNAME = "your-sending-address@gmail.com"
SMTP_PASSWORD = "your-16-character-app-password"
SMTP_FROM_EMAIL = "your-sending-address@gmail.com"
SMTP_FROM_NAME = "YN-12"
```

For Gmail, use a Google **App Password** for the sending account (not your normal Google password); App Passwords require 2-Step Verification and may not be available for every account. For another email provider, use its SMTP host, port and credentials. Port 465 uses SMTP over SSL; other configured ports use STARTTLS.

After saving Secrets, reboot the Streamlit app and create a test account using an email address you control. If SMTP is not configured or delivery fails, the account is still created and the app displays a warning; the user can still sign in. This is a welcome/confirmation email, not an email-address verification system.

## What stays in YN-12

- Local text and vision chat with Ollama
- Tool calling for time, calculations, web search and Wikipedia
- Long-term memory and saved chats
- Image uploads and PDF text extraction
- YN-12 Slate, PDF/DOCX export and optional Google Docs export
- Local ComfyUI image generation, reference-image workflows and video generation

## Important limits

Local inference has no per-generation API bill or provider quota, but it is **not unlimited in practical capacity**: speed, resolution, model size and video length are limited by your computer's RAM, VRAM, storage, and power. Video models can require substantial GPU memory and may run slowly.

For local-only model and media inference, run Streamlit on the same computer as Ollama and ComfyUI (or configure private-network addresses). A hosted Streamlit deployment cannot reach your personal computer's `127.0.0.1`.

Google Drive vault sync and Google Docs export remain optional integrations using the existing Apps Script settings. Web search still needs an internet connection.


## Cloudflare image and video generation

Add these values in Streamlit Community Cloud → App → Settings → Secrets:

```toml
CF_ACCOUNT_ID = "your-cloudflare-account-id"
CF_API_TOKEN = "your-cloudflare-api-token"
```

The token must be allowed to run Workers AI models. Keep it private and never commit it to GitHub.

- Image generation uses Cloudflare Workers AI `@cf/black-forest-labs/flux-1-schnell`.
- Real MP4 video generation uses Cloudflare's `xai/grok-imagine-video` model. It is deliberately disabled by default to prevent unexpected charges.
- To enable real video after reviewing Cloudflare's current pricing, add `CF_ENABLE_PAID_VIDEO = true` to Secrets. The current app requests a 5-second 480p video. Cloudflare lists this model at US$0.05 per second at the default/480p setting, so a 5-second request is approximately US$0.25 before any applicable taxes or account terms.
- Cloudflare video availability and account limits depend on the Cloudflare account. If billing/credits or model access are unavailable, generation will return an error.
- Ollama is still used for the chat model. The app can directly handle clear image/video prompts through Cloudflare when Ollama is unreachable, but general AI chat still requires a reachable Ollama server.
