# YN-12 website feature-parity plan

The website is an additional interface for the existing YN-12 application. The Streamlit app remains the reference implementation and must keep working throughout this project.

## Parity rule

A capability is complete on the website only after its backend, interface, error handling, persistence (where applicable), and a real end-to-end test are in place. A visible button or placeholder does not count as implementation.

## Existing capabilities to preserve

| Existing Streamlit capability | Website status | Required behaviour |
|---|---|---|
| Account creation | API and website signup form implemented; end-to-end deployment test pending | Name, email and password validation; create account in the same user vault |
| Login and logout | API and website login/logout controls implemented; end-to-end deployment test pending | Secure session handling; logout invalidates the session |
| Signup email | API sends welcome email when SMTP environment variables are configured; website reports delivery status | Keep the existing SMTP welcome-email behaviour and show delivery status |
| Password security | API uses the shared PBKDF2 helper and legacy-hash upgrade; website UI not connected | Preserve PBKDF2 password hashing and legacy-hash upgrade behaviour; never send stored hashes to the browser |
| Multi-user Google Drive vault | API adapter implemented; requires server environment configuration; website loads the signed-in user's vault | Keep user data isolated and use the existing Drive vault as the source of truth |
| Saved chat history | API save/load/delete routes implemented; website can list, open and delete chats; new chat saving awaits chat API integration | Load, create, save and delete chats; preserve titles and messages |
| Image/video attachments in saved chats | Not implemented | Restore and download media attachments with the correct chat |
| Long-term memory | API and website list/add/delete controls implemented; deployment test pending | View, manually add, and use conversationally saved memories |
| Search past chats | Not implemented | Search a user's own saved conversations only |
| Ollama-compatible chat | Not implemented | Use configured endpoint, model and optional bearer authentication through the server |
| Ollama connection diagnostics | Not implemented | Show endpoint availability and model details without exposing credentials |
| Image uploads | Not implemented | Preserve image orientation/enhancement and pass image content to the model |
| PDF uploads | Not implemented | Extract PDF text and preserve the existing analysis flow |
| Text/Markdown/Python uploads | Not implemented | Read supported files and include their contents in the request |
| Cloudflare FLUX image generation | Not implemented | Generate images server-side and return viewable/downloadable image bytes |
| Hugging Face Wan 2.2 video generation | Not implemented | Preserve image-to-video flow, queue/quota errors and downloadable MP4 output |
| ComfyUI image workflows | Not implemented | Allow workflow JSON upload and execute it through a safe server-side integration |
| ComfyUI video workflows | Not implemented | Allow workflow JSON upload and execute it through a safe server-side integration |
| Similar-image generation | Not implemented | Preserve the existing reference-image-based generation flow |
| Current time tool | Not implemented | Keep the assistant's IST time tool |
| Calculator tool | Not implemented | Keep the existing basic arithmetic tool |
| Wikipedia lookup | Not implemented | Keep encyclopedic lookup |
| Web search | Not implemented | Keep live web research and return useful source links |
| YN-12 Slate workspace | Not implemented | Preserve split-screen document drafting and Markdown/LaTeX display |
| Slate editing | Not implemented | Edit title and Markdown/LaTeX content and persist it with the chat |
| Slate PDF export | Not implemented | Generate and download the PDF |
| Slate DOCX export | Not implemented | Generate and download the DOCX |
| Google Docs export | Not implemented | Create a Google Doc in the user's Drive and return its link |
| Generated media downloads | Not implemented | Download original generated image and MP4 files |
| Vault sync status | Not implemented | Show synced, not-configured and error states clearly |

## Build sequence

1. Preserve the current Streamlit app and establish this inventory as the acceptance checklist.
2. Build and test a server-side API adapter without moving secrets into the browser.
3. Implement authentication and shared-vault access first.
4. Implement chat, conversation history, memories and file uploads.
5. Implement model tools and research integrations.
6. Implement image/video/ComfyUI workflows and media downloads.
7. Implement Slate, PDF/DOCX export and Google Docs export.
8. Run end-to-end parity tests against the existing Streamlit behaviour before declaring the website complete.

## Security and data rules

- Do not put provider tokens, SMTP credentials, Apps Script secrets, Ollama API keys or service credentials in website files.
- The browser must call only the YN-12 backend over HTTPS.
- Authenticate every user-specific request and enforce per-user data isolation on the server.
- Do not change the existing Streamlit app's data format or vault behaviour without a tested migration and a rollback plan.
- Never delete or overwrite the existing Streamlit app as part of website development.

## Current preview

The current website branch is only a visual frontend preview. Its chat, image/video selectors, file picker and local in-browser history are not connected to the existing AI backend or Google Drive vault. This is intentional and must not be described as feature parity.
