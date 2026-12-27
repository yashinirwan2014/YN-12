# YN-12 Website

The website is the browser interface for YN-12. It connects to the FastAPI service in `api/`; account data and provider credentials stay on the server.

The Streamlit app remains available separately.

## Local preview

Run the API using the instructions in [api/README.md](../api/README.md). It serves this folder at the root URL.

## Workspaces

- Chat, image and video generation.
- File and document analysis.
- Python editor with browser-based execution.
- Website editor with isolated live preview.
- YN-12 Slate with PDF, DOCX and Google Docs export.
- Optional ComfyUI workflows.

The Python runner uses Pyodide inside a sandboxed browser frame. The website preview also runs in a sandboxed frame. Neither executes generated code on the API server.

Provider keys, Google Drive secrets and SMTP credentials must never be added to files in this folder.
