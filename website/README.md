# YN-12 Website

This folder contains the separate browser interface for YN-12. It is intentionally independent of the existing Streamlit app.

## Run locally

Open `index.html` in a browser, or serve this folder with any static file server.

## Backend connection

The interface is currently a frontend preview. It does not contain provider credentials and does not call Cloudflare, Hugging Face, Ollama, Google Drive, or SMTP directly.

When the secure backend API is ready, set `window.YN12_API_BASE` to its public HTTPS base URL before loading `app.js`. The API must implement authenticated `POST /api/chat` requests. Never put API keys, Streamlit secrets, service credentials, or private tokens in this folder.

The existing Streamlit app remains the working application while the API bridge is developed and tested.\n\nSee [FEATURE_PARITY.md](./FEATURE_PARITY.md) for the full acceptance checklist. The website is not considered complete until every listed capability is implemented and tested.
