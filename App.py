import base64
import datetime
import io
import inspect
import time
import json
import os
import re
import smtplib
import ssl
import tempfile
from email.message import EmailMessage
import urllib.parse
import urllib.request

from gradio_client import Client, handle_file
from security import hash_password, verify_password

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from fpdf import FPDF
import pypandoc
import streamlit as st
from ddgs import DDGS
from pypdf import PdfReader

st.set_page_config(page_title="YN-12", page_icon="⚡", layout="wide")

# YN-12 uses local Ollama inference; no hosted model API key is required.
def ist_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))

# ==========================================
# SIGN-UP EMAIL
# ==========================================
def send_signup_email(name: str, recipient: str) -> tuple[bool, str]:
    """Send a welcome/confirmation email after an account is created."""
    required = ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL")
    missing = [key for key in required if not st.secrets.get(key, "")]
    if missing:
        return False, "Email sending is not configured. Add the SMTP settings in Streamlit Secrets."

    host = st.secrets.get("SMTP_HOST", "smtp.gmail.com")
    port = int(st.secrets.get("SMTP_PORT", 465))
    username = str(st.secrets.get("SMTP_USERNAME", "")).strip()
    # Google displays App Passwords in groups; remove spaces before SMTP authentication.
    password = str(st.secrets.get("SMTP_PASSWORD", "")).replace(" ", "").replace("\\n", "").strip()
    sender = str(st.secrets.get("SMTP_FROM_EMAIL", username)).strip()
    sender_name = str(st.secrets.get("SMTP_FROM_NAME", "YN-12")).strip()
    if sender.lower() != username.lower():
        return False, "SMTP_FROM_EMAIL should be the same Gmail address as SMTP_USERNAME when using Gmail SMTP."

    message = EmailMessage()
    message["Subject"] = "Your YN-12 account has been created"
    message["From"] = f"{sender_name} <{sender}>"
    message["To"] = recipient
    message.set_content(
        f"Hi {name},\n\n"
        "Your YN-12 account was created successfully. You can now sign in "
        "using this email address and the password you chose during sign-up.\n\n"
        "If you did not create this account, you can ignore this email.\n\n"
        "— YN-12"
    )

    try:
        if port == 465:
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, context=context, timeout=20) as server:
                server.login(username, password)
                server.send_message(message)
        else:
            context = ssl.create_default_context()
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(username, password)
                server.send_message(message)
        return True, "Confirmation email sent."
    except Exception as error:
        return False, f"Account created, but the confirmation email could not be sent: {error}"

# ==========================================
# PERMANENT GOOGLE DRIVE VAULT (CHATS + MEMORY)
# ==========================================
def load_vault() -> dict:
    url = str(st.secrets.get("APPS_SCRIPT_URL", "")).strip()
    secret = str(st.secrets.get("DRIVE_SECRET", "")).strip()
    if not url or not secret:
        st.session_state["vault_sync_status"] = "not_configured"
        return {"memories": [], "chats": {}}
    try:
        payload = json.dumps({"secret": secret, "action": "load_vault"}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Google Apps Script returned an unexpected vault response.")
        data.setdefault("memories", [])
        data.setdefault("chats", {})
        data.setdefault("users", {})
        st.session_state["vault_sync_status"] = "synced"
        return data
    except Exception as error:
        st.session_state["vault_sync_status"] = f"error: {error}"
        return {"memories": [], "chats": {}, "users": {}}

def save_vault(vault: dict) -> bool:
    """Persist the root account vault and expose sync failures instead of hiding them."""
    if st.session_state.get("current_user") and "root_vault" in st.session_state:
        st.session_state.root_vault["users"][st.session_state.current_user]["vault"] = vault
        vault = st.session_state.root_vault
    url = str(st.secrets.get("APPS_SCRIPT_URL", "")).strip()
    secret = str(st.secrets.get("DRIVE_SECRET", "")).strip()
    if not url or not secret:
        st.session_state["vault_sync_status"] = "not_configured"
        return False
    try:
        payload = json.dumps({"secret": secret, "action": "save_vault", "vault_json": json.dumps(vault)}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as response:
            response.read()
        st.session_state["vault_sync_status"] = "synced"
        return True
    except Exception as error:
        st.session_state["vault_sync_status"] = f"error: {error}"
        return False

def persist_current_chat():
    msgs = st.session_state.messages
    if not msgs:
        return
    cid = st.session_state.current_chat_id
    first_user = next((m["content"] for m in msgs if m["role"] == "user" and m.get("content")), "Saved Chat")
    clean_title = re.sub(r'\s+', ' ', first_user).strip()[:42]
    clean_msgs = []
    for m in msgs:
        saved_imgs = []
        for img_item in m.get("images", []):
            if "bytes" in img_item:
                im = Image.open(io.BytesIO(img_item["bytes"])).convert("RGB")
                im.thumbnail((512, 512))
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=80)
                saved_imgs.append({"b64": base64.b64encode(buf.getvalue()).decode("utf-8"), "caption": img_item.get("caption", ""), "filename": img_item.get("filename", "yn12.jpg")})
        saved_videos = []
        for video_item in m.get("videos", []):
            video_bytes = video_item.get("bytes")
            if video_bytes and len(video_bytes) <= 8 * 1024 * 1024:
                saved_videos.append({"b64": base64.b64encode(video_bytes).decode("utf-8"), "caption": video_item.get("caption", ""), "filename": video_item.get("filename", "yn12.mp4")})
        clean_msgs.append({
            "role": m["role"], "content": m.get("content", ""),
            "tools": m.get("tools", []), "images": saved_imgs, "videos": saved_videos,
        })
        
    st.session_state.vault["chats"][cid] = {
        "title": clean_title,
        "updated": ist_now().strftime("%b %d, %I:%M %p"),
        "messages": clean_msgs,
        "slate_title": st.session_state.slate_title,
        "slate_content": st.session_state.slate_content,
    }
    chats = st.session_state.vault["chats"]
    if len(chats) > 30:
        oldest_key = next(iter(chats))
        del chats[oldest_key]
    save_vault(st.session_state.vault)

# ==========================================
# MULTI-USER AUTH (STORED IN YOUR DRIVE VAULT)
# ==========================================
if "root_vault" not in st.session_state:
    rv = load_vault()
    rv.setdefault("users", {})
    st.session_state.root_vault = rv

if "current_user" not in st.session_state:
    st.session_state.current_user = None

def _hash_pw(pw: str) -> str:
    return hash_password(pw)

if not st.session_state.current_user:
    st.title("⚡ Welcome to YN-12")
    # Keep signup feedback visible after a rerun, including slow SMTP/Drive requests.
    signup_notice = st.session_state.pop("signup_notice", None)
    if signup_notice:
        if signup_notice.get("sent"):
            st.success(signup_notice.get("message", "Account created and welcome email sent."))
        else:
            st.warning(signup_notice.get("message", "Account created, but the welcome email was not sent."))
            st.caption("Your account can still be used. Check the SMTP settings and app logs for the delivery error.")
    tab_login, tab_signup = st.tabs(["🔐 Login", "✨ Create Account"])

    with tab_login:
        with st.form("login_form"):
            email_in = st.text_input("Email").strip().lower()
            p_in = st.text_input("Password", type="password")
            submitted_login = st.form_submit_button("Login", use_container_width=True)
            if submitted_login:
                users_db = st.session_state.root_vault.get("users", {})
                stored_hash = users_db.get(email_in, {}).get("password", "")
                valid_login, needs_upgrade = verify_password(p_in, stored_hash)
                if valid_login:
                    if needs_upgrade:
                        users_db[email_in]["password"] = _hash_pw(p_in)
                        save_vault(st.session_state.root_vault)
                    st.session_state.current_user = email_in
                    st.session_state.vault = users_db[email_in].setdefault("vault", {"memories": [], "chats": {}})
                    st.rerun()
                else:
                    st.error("Invalid email or password.")

    with tab_signup:
        with st.form("signup_form"):
            new_name = st.text_input("Full Name / Username").strip()
            new_email = st.text_input("Email").strip().lower()
            new_p = st.text_input("Choose a Password", type="password")
            submitted_signup = st.form_submit_button("Sign Up", use_container_width=True)
            if submitted_signup:
                users_db = st.session_state.root_vault.setdefault("users", {})
                if not new_name or not new_email or not new_p:
                    st.warning("Please fill in your name, email, and password.")
                elif "@" not in new_email or "." not in new_email:
                    st.warning("Please enter a valid email address.")
                elif len(new_p) < 10:
                    st.warning("Use a password with at least 10 characters.")
                elif new_email in users_db:
                    st.error("An account with this email already exists!")
                else:
                    users_db[new_email] = {
                        "name": new_name,
                        "password": _hash_pw(new_p),
                        "vault": {"memories": [], "chats": {}},
                    }
                    # Attempt delivery and preserve the exact result across the rerun.
                    email_sent, email_status = send_signup_email(new_name, new_email)
                    save_vault(st.session_state.root_vault)
                    st.session_state.signup_notice = {
                        "sent": email_sent,
                        "message": f"Account created. {email_status}",
                    }
                    st.rerun()
    st.stop()
    
defaults = {
    "current_chat_id": f"chat_{ist_now().strftime('%Y%m%d_%H%M%S')}",
    "messages": [],
    "tools_used": [],
    "turn_images": [],
    "turn_videos": [],
    "latest_image_bytes": None,
    "slate_open": False,
    "slate_title": "Untitled Document",
    "slate_content": "",
    "slate_edit": False,
    "last_doc_url": "",
    "last_pdf_bytes": None,
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

# ==========================================
# IMAGE DECODING & DOCUMENT BUILDERS
# ==========================================
def prepare_uploaded_image(raw_bytes: bytes) -> tuple[bytes, bytes]:
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img).convert("RGB")
    orig_buf = io.BytesIO()
    img.save(orig_buf, format="PNG")
    scan = img.copy()
    if scan.width < 1400:
        scale = 1400 / max(scan.width, 1)
        scan = scan.resize((int(scan.width * scale), int(scan.height * scale)), Image.Resampling.LANCZOS)
    scan = ImageOps.autocontrast(scan, cutoff=1)
    scan = ImageEnhance.Contrast(scan).enhance(1.25)
    scan = scan.filter(ImageFilter.UnsharpMask(radius=1.5, percent=135, threshold=3))
    scan_buf = io.BytesIO()
    scan.save(scan_buf, format="PNG")
    return orig_buf.getvalue(), scan_buf.getvalue()

def clean_inline_math(text: str) -> str:
    replacements = {
        r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\delta": "δ",
        r"\Delta": "Δ", r"\varepsilon": "ε", r"\epsilon": "ε", r"\theta": "θ",
        r"\lambda": "λ", r"\mu": "μ", r"\pi": "π", r"\rho": "ρ",
        r"\sigma": "σ", r"\phi": "φ", r"\omega": "ω", r"\Omega": "Ω",
        r"\times": "×", r"\cdot": "·", r"\pm": "±", r"\approx": "≈",
        r"\neq": "≠", r"\leq": "≤", r"\geq": "≥", r"\infty": "∞",
        r"\rightarrow": "→", r"\to": "→", r"\Rightarrow": "⇒",
        r"\degree": "°", r"^\circ": "°", r"^2": "²", r"^3": "³",
    }
    def repl(match):
        expr = match.group(1)
        for k, v in replacements.items():
            expr = expr.replace(k, v)
        return expr
    return re.sub(r'(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)', repl, text)

def render_latex_png(latex_expr: str, out_path: str) -> bool:
    expr = latex_expr.strip().replace(r"\text{", r"\mathrm{")
    expr = expr.replace(r"\implies", r"\Rightarrow").replace(r"\iff", r"\Leftrightarrow")
    try:
        fig = plt.figure(figsize=(0.01, 0.01))
        fig.text(0, 0, f"${expr}$", fontsize=15)
        fig.savefig(out_path, dpi=220, bbox_inches="tight", pad_inches=0.12, facecolor="white")
        plt.close(fig)
        return True
    except Exception:
        plt.close("all")
        return False

def build_pdf_bytes(title: str, markdown_content: str) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    ttf_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    pdf.add_font("DejaVu", "", os.path.join(ttf_dir, "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", os.path.join(ttf_dir, "DejaVuSans-Bold.ttf"))

    pdf.set_font("DejaVu", "B", 18)
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(0, 10, title)
    pdf.ln(3)

    parts = re.split(r'\$\$(.+?)\$\$', markdown_content, flags=re.DOTALL)
    temp_imgs = []
    try:
        for idx, part in enumerate(parts):
            if idx % 2 == 1:
                tmp_png = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
                temp_imgs.append(tmp_png)
                if render_latex_png(part, tmp_png):
                    with Image.open(tmp_png) as im:
                        px_w, px_h = im.size
                    w_mm = min((px_w / 220.0) * 25.4, 165.0)
                    h_mm = w_mm * (px_h / max(px_w, 1))
                    if pdf.get_y() + h_mm + 6 > pdf.h - pdf.b_margin:
                        pdf.add_page()
                    pdf.image(tmp_png, x=(pdf.w - w_mm) / 2, w=w_mm)
                    pdf.ln(4)
                else:
                    pdf.set_font("DejaVu", "", 11)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(0, 7, part.strip())
            else:
                for raw_line in part.splitlines():
                    line = clean_inline_math(raw_line.strip()).replace("**", "")
                    if not line:
                        pdf.ln(3)
                        continue
                    pdf.set_x(pdf.l_margin)
                    if line.startswith("### "):
                        pdf.set_font("DejaVu", "B", 12)
                        pdf.multi_cell(0, 7, line[4:])
                    elif line.startswith("## "):
                        pdf.set_font("DejaVu", "B", 14)
                        pdf.multi_cell(0, 8, line[3:])
                    elif line.startswith("# "):
                        pdf.set_font("DejaVu", "B", 15)
                        pdf.multi_cell(0, 9, line[2:])
                    elif line.startswith("- ") or line.startswith("* "):
                        pdf.set_font("DejaVu", "", 11)
                        pdf.multi_cell(0, 6.5, "• " + line[2:])
                    else:
                        pdf.set_font("DejaVu", "", 11)
                        pdf.multi_cell(0, 6.5, line)
        return bytes(pdf.output())
    finally:
        for p in temp_imgs:
            if os.path.exists(p):
                os.remove(p)

def build_docx_bytes(title: str, markdown_content: str) -> bytes:
    full_md = f"# {title}\n\n{markdown_content}"
    tmp_docx = tempfile.NamedTemporaryFile(suffix=".docx", delete=False).name
    try:
        pypandoc.convert_text(full_md, "docx", format="markdown+tex_math_dollars", outputfile=tmp_docx)
        with open(tmp_docx, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(tmp_docx):
            os.remove(tmp_docx)

def push_to_google_docs(title: str, markdown_content: str) -> str:
    url = st.secrets.get("APPS_SCRIPT_URL", "")
    secret = st.secrets.get("DRIVE_SECRET", "")
    if not url or not secret:
        return "ERROR: Add APPS_SCRIPT_URL and DRIVE_SECRET in Secrets."
    docx_bytes = build_docx_bytes(title, markdown_content)
    payload = json.dumps({
        "secret": secret,
        "title": title,
        "docx_base64": base64.b64encode(docx_bytes).decode("utf-8"),
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    if "url" in res:
        return res["url"]
    return f"ERROR: {res.get('error', 'Unknown error')}"
# === START OF PART 2 ===
def get_current_time() -> str:
    """Returns the current date and time in IST."""
    st.session_state.tools_used.append("🕒 Time")
    return ist_now().strftime("%A, %B %d, %Y at %I:%M:%S %p IST")

def calculate_math(expression: str) -> str:
    """Evaluates a basic math expression accurately."""
    st.session_state.tools_used.append("🧮 Math")
    if not re.match(r'^[0-9+\-*/().%\s*]+$', expression):
        return "Error: Only basic math numbers and operators (+, -, *, /, **) are allowed."
    try:
        return str(eval(expression))
    except Exception as e:
        return f"Math error: {e}"

def search_wikipedia(topic: str) -> str:
    """Searches Wikipedia for accurate encyclopedic facts and summaries."""
    st.session_state.tools_used.append(f"📚 Wikipedia ({topic})")
    headers = {"User-Agent": "YN12-Agent/1.0"}
    try:
        s_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(topic)}&format=json&srlimit=1"
        with urllib.request.urlopen(urllib.request.Request(s_url, headers=headers), timeout=10) as r:
            hits = json.loads(r.read().decode("utf-8")).get("query", {}).get("search", [])
        if not hits:
            return f"No Wikipedia page found for '{topic}'."
        title = hits[0]["title"].replace(" ", "_")
        p_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(title)}"
        with urllib.request.urlopen(urllib.request.Request(p_url, headers=headers), timeout=10) as r2:
            page = json.loads(r2.read().decode("utf-8"))
        return f"Title: {page.get('title', title)}\nSummary: {page.get('extract', '')}\nLink: {page.get('content_urls', {}).get('desktop', {}).get('page', '')}"
    except Exception as e:
        return f"Wikipedia error: {e}"

def search_web(query: str) -> str:
    """Searches the live internet for recent news, facts, or web info."""
    st.session_state.tools_used.append(f"🌐 Web ({query})")
    try:
        results = DDGS().text(query, max_results=5)
        if not results:
            return "No web results found."
        return "\n\n".join(f"- {r.get('title','')}\n  {r.get('body','')}\n  {r.get('href','')}" for r in results)
    except Exception as e:
        return f"Web search error: {e}"

def open_slate(title: str, markdown_content: str) -> str:
    """Opens or updates the live split-screen YN-12 Slate document workspace with Markdown + LaTeX."""
    st.session_state.tools_used.append(f"📋 YN-12 Slate ({title})")
    st.session_state.slate_open = True
    st.session_state.slate_title = title
    st.session_state.slate_content = markdown_content
    st.session_state.last_pdf_bytes = build_pdf_bytes(title, markdown_content)
    st.session_state.last_doc_url = ""
    return f"Opened '{title}' inside YN-12 Slate! Downloadable PDF is ready."

def export_slate_to_google_docs() -> str:
    """Exports the current YN-12 Slate document into the user's Google Drive as a real Google Doc."""
    st.session_state.tools_used.append("📘 Google Docs Export")
    if not st.session_state.slate_content.strip():
        return "YN-12 Slate is empty! First draft a document with open_slate."
    res = push_to_google_docs(st.session_state.slate_title, st.session_state.slate_content)
    if res.startswith("http"):
        st.session_state.last_doc_url = res
        return f"Created live Google Doc: {res}"
    return res
def _cloudflare_credentials() -> tuple[str, str]:
    account_id = st.secrets.get("CF_ACCOUNT_ID", "").strip()
    api_token = st.secrets.get("CF_API_TOKEN", "").strip()
    if not account_id or not api_token:
        raise ValueError("Cloudflare is not configured. Add CF_ACCOUNT_ID and CF_API_TOKEN to Streamlit Secrets.")
    return account_id, api_token


def _cf_flux_image(prompt_text: str) -> bytes:
    """Generate an image with Cloudflare Workers AI FLUX.1-schnell."""
    account_id, api_token = _cloudflare_credentials()
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    payload = json.dumps({"prompt": prompt_text[:2048], "steps": 8}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not data.get("success"):
        raise RuntimeError(str(data.get("errors") or data.get("messages") or "Cloudflare image generation failed"))
    image_data = data.get("result", {}).get("image")
    if not image_data:
        raise RuntimeError("Cloudflare returned no image data.")
    return base64.b64decode(image_data)


def _cf_grok_video(prompt_text: str) -> bytes:
    """Generate a real short video using Cloudflare's xAI Grok Imagine Video model."""
    account_id, api_token = _cloudflare_credentials()
    enabled = str(st.secrets.get("CF_ENABLE_PAID_VIDEO", "false")).strip().lower() in ("1", "true", "yes", "on")
    if not enabled:
        raise ValueError(
            "Real Cloudflare video generation is disabled to prevent unexpected charges. "
            "Review Cloudflare's per-second pricing, then set CF_ENABLE_PAID_VIDEO = true in Streamlit Secrets to enable it."
        )
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run"
    payload = json.dumps({
        "model": "xai/grok-imagine-video",
        "input": {
            "prompt": prompt_text[:2000],
            "aspect_ratio": "16:9",
            "duration": 5,
            "resolution": "480p",
        },
    }).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not data.get("success", True):
        raise RuntimeError(str(data.get("errors") or data.get("messages") or "Cloudflare video generation failed"))
    result = data.get("result") or {}
    video_url = result.get("video")
    if not video_url:
        raise RuntimeError(f"Cloudflare did not return a completed video: {result}")
    with urllib.request.urlopen(video_url, timeout=180) as response:
        video_bytes = response.read()
    if not video_bytes:
        raise RuntimeError("Cloudflare returned an empty video.")
    return video_bytes


def _comfyui_base() -> str:
    return st.session_state.get("comfyui_url", "http://127.0.0.1:8188").rstrip("/")

def _load_workflow(kind: str) -> dict:
    raw = st.session_state.get(f"{kind}_workflow_json")
    if not raw:
        raise ValueError(f"Upload a local ComfyUI {kind} API workflow in the sidebar first.")
    return json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)

def _replace_prompt_placeholder(value, prompt: str):
    if isinstance(value, dict):
        return {k: _replace_prompt_placeholder(v, prompt) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace_prompt_placeholder(v, prompt) for v in value]
    if isinstance(value, str):
        return value.replace("__PROMPT__", prompt)
    return value

def _comfyui_upload_image(image_bytes: bytes) -> str:
    boundary = b"----YN12ReferenceUpload"
    body = (
        b"--" + boundary + b"\r\n"
        b'Content-Disposition: form-data; name="image"; filename="yn12-reference.png"\r\n'
        b"Content-Type: image/png\r\n\r\n"
        + image_bytes + b"\r\n--" + boundary + b"--\r\n"
    )
    request = urllib.request.Request(
        f"{_comfyui_base()}/upload/image", data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary.decode("ascii")},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))
    return result.get("name", "")

def _replace_image_placeholder(value, image_name: str):
    if isinstance(value, dict):
        return {k: _replace_image_placeholder(v, image_name) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace_image_placeholder(v, image_name) for v in value]
    if isinstance(value, str):
        return value.replace("__IMAGE__", image_name)
    return value

def _comfyui_generate(prompt_text: str, kind: str, reference_image: bytes | None = None) -> tuple[bytes, str]:
    workflow = _replace_prompt_placeholder(_load_workflow(kind), prompt_text)
    if reference_image:
        image_name = _comfyui_upload_image(reference_image)
        if not image_name:
            raise RuntimeError("ComfyUI did not accept the reference image.")
        workflow = _replace_image_placeholder(workflow, image_name)
    base = _comfyui_base()
    payload = json.dumps({"prompt": workflow, "client_id": "yn12-local"}).encode("utf-8")
    req = urllib.request.Request(f"{base}/prompt", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as response:
        queued = json.loads(response.read().decode("utf-8"))
    prompt_id = queued.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI did not return a prompt_id: {queued}")
    deadline = time.time() + 1800
    while time.time() < deadline:
        time.sleep(2)
        with urllib.request.urlopen(f"{base}/history/{prompt_id}", timeout=30) as response:
            history = json.loads(response.read().decode("utf-8"))
        record = history.get(prompt_id, {})
        files = []
        for node_output in record.get("outputs", {}).values():
            for category in ("videos", "gifs", "images"):
                for item in node_output.get(category, []):
                    files.append((item, category))
        if files:
            preferred = ("videos", "gifs", "images") if kind == "video" else ("images", "gifs", "videos")
            files.sort(key=lambda pair: preferred.index(pair[1]))
            item, category = files[0]
            query = urllib.parse.urlencode({"filename": item["filename"], "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")})
            with urllib.request.urlopen(f"{base}/view?{query}", timeout=120) as response:
                return response.read(), item["filename"]
        if record.get("status", {}).get("status_str") == "error":
            raise RuntimeError("ComfyUI workflow failed. Check the local ComfyUI console.")
    raise TimeoutError("ComfyUI did not finish within 30 minutes.")

def generate_image(detailed_prompt: str, aspect_ratio: str = "square") -> str:
    """Generates an image through Cloudflare Workers AI, with ComfyUI as an optional fallback."""
    st.session_state.tools_used.append("🎨 YN-12 Vision (Cloudflare FLUX)")
    try:
        data = _cf_flux_image(detailed_prompt)
        st.session_state.turn_images.append({
            "bytes": data,
            "caption": detailed_prompt[:140],
            "filename": f"yn12_art_{len(st.session_state.messages)}.png",
        })
        return "Cloudflare image generated and displayed."
    except Exception as cloudflare_error:
        return f"Cloudflare image generation failed: {cloudflare_error}"


def generate_similar_image(instruction_and_style_prompt: str) -> str:
    """Creates a prompt-guided image variation using Cloudflare FLUX."""
    st.session_state.tools_used.append("🖼️ YN-12 Style-Match (Cloudflare FLUX)")
    try:
        data = _cf_flux_image(instruction_and_style_prompt)
        st.session_state.turn_images.append({
            "bytes": data,
            "caption": instruction_and_style_prompt[:120],
            "filename": f"yn12_remix_{len(st.session_state.messages)}.png",
        })
        return "Cloudflare image variation generated and displayed. Note: FLUX.1-schnell uses the written prompt, not pixel-level reference-image editing."
    except Exception as e:
        return f"Cloudflare image variation failed: {e}"


def _latest_video_reference_image() -> bytes | None:
    """Find the newest uploaded or generated image to animate."""
    for item in reversed(st.session_state.get("turn_images", [])):
        if item.get("bytes"):
            return item["bytes"]
    for message in reversed(st.session_state.get("messages", [])):
        for item in reversed(message.get("images", [])):
            if item.get("bytes"):
                return item["bytes"]
    latest = st.session_state.get("latest_image_bytes")
    return latest if latest else None


def _wan22_video(image_bytes: bytes, prompt_text: str) -> bytes:
    """Call the public Wan 2.2 ZeroGPU Space and return its generated MP4."""
    space_id = str(st.secrets.get(
        "hf_video_space", "zerogpu-aoti/wan2-2-fp8da-aoti-faster"
    )).strip() or "zerogpu-aoti/wan2-2-fp8da-aoti-faster"
    token = str(st.secrets.get("HF_TOKEN", st.secrets.get("hf_token", ""))).strip()
    client = Client(space_id, token=token or None, verbose=False)

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as image_file:
        image_file.write(image_bytes)
        image_path = image_file.name

    try:
        job = client.submit(
            input_image=handle_file(image_path),
            prompt=prompt_text[:2000],
            steps=4,
            duration_seconds=2.0,
            guidance_scale=1.0,
            guidance_scale_2=1.0,
            seed=42,
            randomize_seed=True,
            api_name="/generate_video",
        )
        result = job.result()
    finally:
        try:
            os.remove(image_path)
        except OSError:
            pass

    video_result = result[0] if isinstance(result, (tuple, list)) else result
    if isinstance(video_result, dict):
        video_path = video_result.get("path")
        video_url = video_result.get("url")
        if video_path and os.path.isfile(video_path):
            with open(video_path, "rb") as output_file:
                video_bytes = output_file.read()
        elif video_url:
            with urllib.request.urlopen(video_url, timeout=180) as response:
                video_bytes = response.read()
        else:
            raise RuntimeError(f"Wan 2.2 returned an unrecognized video result: {video_result}")
    elif isinstance(video_result, str) and os.path.isfile(video_result):
        with open(video_result, "rb") as output_file:
            video_bytes = output_file.read()
    elif isinstance(video_result, str) and video_result.startswith(("http://", "https://")):
        with urllib.request.urlopen(video_result, timeout=180) as response:
            video_bytes = response.read()
    else:
        raise RuntimeError(f"Wan 2.2 returned an unrecognized video result: {video_result}")

    if not video_bytes:
        raise RuntimeError("Wan 2.2 returned an empty video.")
    return video_bytes


def generate_video(scene_prompt: str) -> str:
    """Generate a short MP4 using the free public Wan 2.2 ZeroGPU Space."""
    st.session_state.tools_used.append("🎬 YN-12 Motion (Hugging Face Wan 2.2 ZeroGPU)")
    try:
        reference_image = _latest_video_reference_image()
        created_frame = False
        if reference_image is None:
            frame_prompt = (
                "Create a polished cinematic opening frame for this short video: "
                + scene_prompt[:1500]
                + ". One coherent scene, strong composition, no captions or text."
            )
            reference_image = _cf_flux_image(frame_prompt)
            created_frame = True
            st.session_state.turn_images.append({
                "bytes": reference_image,
                "caption": "Starting frame for Wan 2.2 video",
                "filename": f"yn12_video_frame_{len(st.session_state.messages)}.png",
            })

        data = _wan22_video(reference_image, scene_prompt)
        st.session_state.turn_videos.append({
            "bytes": data,
            "caption": scene_prompt[:120],
            "filename": f"yn12_video_{len(st.session_state.messages)}.mp4",
        })
        if created_frame:
            return "Video generated with Wan 2.2 using a starting frame created by Cloudflare FLUX."
        return "Video generated with Wan 2.2 from your reference image."
    except Exception as e:
        return f"Hugging Face Wan 2.2 video generation failed: {e}"

def save_memory(fact: str) -> str:
    """Saves an important personal fact, goal, preference, or key takeaway into YN-12's permanent cross-chat memory."""
    st.session_state.tools_used.append("🧠 Saved Memory")
    memories = st.session_state.vault.setdefault("memories", [])
    if fact not in memories:
        memories.append(fact)
        save_vault(st.session_state.vault)
    return f"Remembered permanently: '{fact}'"

def search_past_chats(keyword: str = "") -> str:
    """Searches all saved previous conversations so YN-12 can reference past chats inside a brand-new chat!"""
    st.session_state.tools_used.append(f"🔎 Past Chats ({keyword or 'recent'})")
    chats = st.session_state.vault.get("chats", {})
    if not chats:
        return "No saved past chats yet."
    matches = []
    kw = keyword.lower().strip()
    for cid, cdata in reversed(list(chats.items())):
        if cid == st.session_state.current_chat_id:
            continue
        convo_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in cdata.get("messages", []))
        if not kw or kw in cdata.get("title", "").lower() or kw in convo_text.lower():
            matches.append(f"### Chat '{cdata.get('title')}' ({cdata.get('updated')})\n{convo_text[:2500]}")
        if len(matches) >= 3:
            break
    return "\n\n---\n\n".join(matches) if matches else f"No past chats matched '{keyword}'."

def _tool_schema(fn) -> dict:
    signature = inspect.signature(fn)
    properties, required = {}, []
    for name, param in signature.parameters.items():
        annotation = param.annotation
        kind = "integer" if annotation is int else "number" if annotation is float else "boolean" if annotation is bool else "string"
        properties[name] = {"type": kind}
        if param.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "function", "function": {"name": fn.__name__, "description": inspect.getdoc(fn) or fn.__name__, "parameters": {"type": "object", "properties": properties, "required": required}}}

class LocalOllamaChat:
    """Ollama chat client with local tool execution and image support."""
    def __init__(self, system_prompt: str, tool_functions: list, history: list | None = None):
        self.tool_functions = {fn.__name__: fn for fn in tool_functions}
        self.tools = [_tool_schema(fn) for fn in tool_functions]
        self.messages = [{"role": "system", "content": system_prompt}]
        if history:
            for item in history:
                content = item.get("content", "").strip()
                if content:
                    self.messages.append({"role": "user" if item.get("role") == "user" else "assistant", "content": content})

    def send_message(self, parts):
        text_parts, images = [], []
        for part in parts:
            if isinstance(part, dict) and part.get("image"):
                images.append(part["image"])
            elif isinstance(part, str):
                text_parts.append(part)
        user_message = {"role": "user", "content": "\n".join(text_parts)}
        if images:
            user_message["images"] = images
        self.messages.append(user_message)
        base = st.session_state.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
        model = st.session_state.get("ollama_model", "qwen3-vl:8b")
        api_key = str(st.secrets.get("OLLAMA_API_KEY", "")).strip()
        parsed_base = urllib.parse.urlparse(base)
        if parsed_base.scheme not in ("http", "https") or not parsed_base.netloc:
            raise ValueError("Enter a valid Ollama URL beginning with http:// or https://.")
        if api_key and parsed_base.scheme != "https" and parsed_base.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("Use an HTTPS Ollama endpoint when OLLAMA_API_KEY is configured.")
        for _ in range(8):
            payload = {"model": model, "messages": self.messages, "tools": self.tools, "stream": False, "options": {"temperature": 0.6}}
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            request = urllib.request.Request(f"{base}/api/chat", data=json.dumps(payload).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(request, timeout=600) as response:
                result = json.loads(response.read().decode("utf-8"))
            message = result.get("message", {})
            self.messages.append(message)
            calls = message.get("tool_calls", [])
            if not calls:
                return type("LocalResponse", (), {"text": message.get("content", "")})()
            for call in calls:
                function = call.get("function", {})
                name, args = function.get("name", ""), function.get("arguments", {}) or {}
                target = self.tool_functions.get(name)
                try:
                    output = str(target(**args)) if target else f"Tool not found: {name}"
                except Exception as error:
                    output = f"Tool error: {error}"
                self.messages.append({"role": "tool", "tool_name": name, "content": output})
        raise RuntimeError("Local model exceeded the tool-call limit for one turn.")

def create_agent(past_messages: list | None = None):
    memories = st.session_state.vault.get("memories", [])
    recent_titles = [f"- {c.get('title')} ({c.get('updated')})" for c in list(st.session_state.vault.get("chats", {}).values())[-8:]]
    mem_block = "\n".join(f"- {m}" for m in memories) if memories else "None saved yet."
    chat_block = "\n".join(recent_titles) if recent_titles else "None yet."
    system_prompt = (
        "You are YN-12, a multimodal AI agent running locally on the user's computer.\n"
        f"USER'S LONG-TERM MEMORY:\n{mem_block}\n\nUSER'S SAVED PAST CHATS:\n{chat_block}\n\n"
        "RULES:\n"
        "1. Call save_memory for important facts the user asks you to remember; call search_past_chats for previous-chat questions.\n"
        "2. Transcribe uploaded Math/Physics/Chemistry questions carefully and solve step by step with LaTeX.\n"
        "3. Use generate_similar_image for reference-image remixes and generate_image for new images.\n"
        "4. Use generate_video for actual motion/video requests. Video uses the public Hugging Face Wan 2.2 ZeroGPU Space; when no reference image is available, create a starting frame with Cloudflare FLUX. Paid Cloudflare video is not used.\n"
        "5. Use open_slate for study sheets and export_slate_to_google_docs for Google Docs.\n"
        "6. Use search_web or search_wikipedia for research. Never claim media was created unless the tool succeeds."
    )
    functions = [get_current_time, calculate_math, search_wikipedia, search_web, open_slate, export_slate_to_google_docs, generate_image, generate_similar_image, generate_video, save_memory, search_past_chats]
    return LocalOllamaChat(system_prompt, functions, past_messages)

def check_ollama_connection(base_url: str) -> tuple[bool, str]:
    """Check whether the configured Ollama-compatible endpoint responds."""
    base = base_url.rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False, "Invalid URL"
    headers = {}
    api_key = str(st.secrets.get("OLLAMA_API_KEY", "")).strip()
    if api_key:
        if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1"):
            return False, "Remote endpoints with an API key must use HTTPS"
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        request = urllib.request.Request(f"{base}/api/tags", headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
        models = [item.get("name", "") for item in data.get("models", []) if item.get("name")]
        return True, ", ".join(models[:3]) if models else "Endpoint reachable"
    except Exception as error:
        return False, str(error)[:160]

if "agent" not in st.session_state:
    st.session_state.agent = create_agent()

with st.sidebar:
    st.subheader("🖥️ AI connection")
    default_ollama_url = str(st.secrets.get("OLLAMA_BASE_URL", os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")))
    st.session_state.ollama_url = st.text_input("Ollama URL", value=st.session_state.get("ollama_url", default_ollama_url), help="On Streamlit Cloud, 127.0.0.1 points to the cloud container, not your phone or PC. Use a reachable HTTPS endpoint.")
    ollama_ok, ollama_detail = check_ollama_connection(st.session_state.ollama_url)
    if ollama_ok:
        st.success(f"AI endpoint connected · {ollama_detail}")
    else:
        st.warning(f"AI endpoint unavailable · {ollama_detail}")
    cloudflare_ready = bool(st.secrets.get("CF_ACCOUNT_ID", "") and st.secrets.get("CF_API_TOKEN", ""))
    st.caption("Image generation: " + ("configured" if cloudflare_ready else "not configured"))
    st.caption("Video generation: public Hugging Face Wan 2.2 · free quota/queue applies")
    st.session_state.ollama_model = st.text_input("Ollama model", value=st.session_state.get("ollama_model", "qwen3-vl:8b"))
    st.session_state.comfyui_url = st.text_input("ComfyUI URL", value=st.session_state.get("comfyui_url", "http://127.0.0.1:8188"))
    st.caption("Images use Cloudflare FLUX. Videos use the public Hugging Face Wan 2.2 ZeroGPU Space; a starting image is required.")
    image_flow = st.file_uploader("Local image workflow (ComfyUI API JSON)", type=["json"], key="image_flow_upload")
    video_flow = st.file_uploader("Local video workflow (ComfyUI API JSON)", type=["json"], key="video_flow_upload")
    if image_flow:
        st.session_state.image_workflow_json = image_flow.getvalue()
    if video_flow:
        st.session_state.video_workflow_json = video_flow.getvalue()
    st.caption("Chat uses your configured Ollama endpoint · Images use Cloudflare FLUX · Videos use Hugging Face Wan 2.2.")
    vault_state = st.session_state.get("vault_sync_status", "unknown")
    if vault_state == "synced":
        st.caption("Google Drive vault: synced")
    elif vault_state == "not_configured":
        st.warning("Google Drive sync is not configured. Account and chat data may not persist after the session ends.")
    elif str(vault_state).startswith("error:"):
        st.warning("Google Drive sync failed. Check APPS_SCRIPT_URL, DRIVE_SECRET and Apps Script access.")
    st.divider()
    st.caption(f"👤 Signed in as **{st.session_state.current_user}**")
    if st.button("🚪 Logout", use_container_width=True):
        for k in ["current_user", "vault", "messages", "agent"]:
            st.session_state.pop(k, None)
        st.rerun()
        
    st.header("⚡ YN-12 Memory")
    if st.button("➕ New Chat", use_container_width=True):
        st.session_state.current_chat_id = f"chat_{ist_now().strftime('%Y%m%d_%H%M%S')}"
        st.session_state.messages = []
        st.session_state.agent = create_agent()
        st.session_state.latest_image_bytes = None
        st.session_state.slate_open = False
        st.session_state.slate_content = ""
        st.session_state.last_doc_url = ""
        st.session_state.last_pdf_bytes = None
        st.rerun()

    st.divider()
    st.subheader("💬 Saved Chats")
    saved_chats = st.session_state.vault.get("chats", {})
    if not saved_chats:
        st.caption("Your chats auto-save to Google Drive!")
    else:
        for cid, cdata in reversed(list(saved_chats.items())):
            c1, c2 = st.columns([4, 1])
            with c1:
                if st.button(f"💬 {cdata.get('title', 'Chat')}", key=f"load_{cid}", use_container_width=True):
                    st.session_state.current_chat_id = cid
                    loaded_msgs = []
                    for m in cdata.get("messages", []):
                        restored_imgs = [{"bytes": base64.b64decode(img["b64"]), "caption": img.get("caption", ""), "filename": img.get("filename", "yn12.jpg")} for img in m.get("images", []) if "b64" in img]
                        restored_videos = [{"bytes": base64.b64decode(video["b64"]), "caption": video.get("caption", ""), "filename": video.get("filename", "yn12.mp4")} for video in m.get("videos", []) if "b64" in video]
                        loaded_msgs.append({**m, "images": restored_imgs, "videos": restored_videos})
                    st.session_state.messages = loaded_msgs
                    
                    st.session_state.slate_title = cdata.get("slate_title", "Untitled Document")
                    st.session_state.slate_content = cdata.get("slate_content", "")
                    st.session_state.slate_open = bool(st.session_state.slate_content)
                    st.session_state.last_pdf_bytes = None
                    st.session_state.last_doc_url = ""
                    st.session_state.agent = create_agent(st.session_state.messages)
                    st.rerun()
            with c2:
                if st.button("🗑️", key=f"del_{cid}"):
                    del st.session_state.vault["chats"][cid]
                    save_vault(st.session_state.vault)
                    st.rerun()

    st.divider()
    with st.expander(f"🧠 Long-Term Memory ({len(st.session_state.vault.get('memories', []))})"):
        mems = st.session_state.vault.get("memories", [])
        if not mems:
            st.caption("Tell YN-12 'Remember that...' in any chat!")
        for mem in mems:
            st.write(f"• {mem}")
        new_mem = st.text_input("Add memory manually", placeholder="e.g. Preparing for JEE 2027")
        if st.button("💾 Save Fact") and new_mem.strip():
            st.session_state.vault["memories"].append(new_mem.strip())
            save_vault(st.session_state.vault)
            st.session_state.agent = create_agent(st.session_state.messages)
            st.rerun()

top1, top2, top3 = st.columns([5.2, 1.5, 1.2])
with top1:
    st.title("⚡ YN-12")
with top2:
    if st.button("📋 Slate", use_container_width=True):
        st.session_state.slate_open = not st.session_state.slate_open
        st.rerun()
with top3:
    if st.button("🚪 Logout", use_container_width=True, key="topbar_logout"):
        for key in ["current_user", "vault", "messages", "agent"]:
            st.session_state.pop(key, None)
        st.rerun()

if st.session_state.slate_open:
    col_chat, col_slate = st.columns([1, 1.15], gap="medium")
else:
    col_chat = st.container()
    col_slate = None

with col_chat:
    chat_box = st.container(height=540, border=True) if st.session_state.slate_open else st.container()
    with chat_box:
        if not st.session_state.messages:
            st.caption("Attach notes/Pinterest pics with **+**, check **Saved Chats** in the sidebar, or reference past chats anytime!")
        for i, msg in enumerate(st.session_state.messages):
            with st.chat_message(msg["role"]):
                if msg.get("tools"):
                    st.caption(f"🛠️ Used: {', '.join(msg['tools'])}")
                if msg.get("content"):
                    st.markdown(msg["content"])
                for idx_img, img_info in enumerate(msg.get("images", [])):
                    st.image(img_info["bytes"], caption=img_info.get("caption", ""), use_container_width=True)
                    if msg["role"] == "assistant":
                        st.download_button(
                            label="⬇️ Download HD Image",
                            data=img_info["bytes"],
                            file_name=img_info["filename"],
                            mime="image/png",
                            key=f"img_dl_{i}_{idx_img}",
                        )
                for idx_vid, vid_info in enumerate(msg.get("videos", [])):
                    st.video(vid_info["bytes"])
                    st.download_button(
                       label="⬇ Download MP4 Video",
                       data=vid_info["bytes"],
                       file_name=vid_info["filename"],
                       mime="video/mp4",
                       key=f"vid_dl_{i}_{idx_vid}",
                       )
                
if col_slate is not None:
    with col_slate:
        with st.container(height=540, border=True):
            h1, h2 = st.columns([3, 1])
            with h1:
                st.subheader(f"📋 {st.session_state.slate_title}")
            with h2:
                st.session_state.slate_edit = st.toggle("✏️ Edit", value=st.session_state.slate_edit)

            b1, b2, b3 = st.columns(3)
            with b1:
                if st.session_state.slate_content:
                    pdf_data = st.session_state.last_pdf_bytes or build_pdf_bytes(
                        st.session_state.slate_title, st.session_state.slate_content
                    )
                    safe_pdf = re.sub(r'[^a-zA-Z0-9_-]', '_', st.session_state.slate_title) + ".pdf"
                    st.download_button("📄 PDF", data=pdf_data, file_name=safe_pdf, mime="application/pdf", use_container_width=True)
            with b2:
                if st.session_state.slate_content:
                    if st.button("📘 Google Doc", use_container_width=True):
                        with st.spinner("Creating live Google Doc..."):
                            res = push_to_google_docs(st.session_state.slate_title, st.session_state.slate_content)
                        if res.startswith("http"):
                            st.session_state.last_doc_url = res
                        else:
                            st.warning(res)
            with b3:
                if st.session_state.slate_content:
                    docx_data = build_docx_bytes(st.session_state.slate_title, st.session_state.slate_content)
                    safe_docx = re.sub(r'[^a-zA-Z0-9_-]', '_', st.session_state.slate_title) + ".docx"
                    st.download_button("⬇️ .docx", data=docx_data, file_name=safe_docx, mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", use_container_width=True)

            if st.session_state.last_doc_url:
                st.success(f"✅ Live Google Doc ready! [**Open in Google Docs ↗**]({st.session_state.last_doc_url})")

            st.divider()

            if st.session_state.slate_edit:
                st.session_state.slate_title = st.text_input("Title", value=st.session_state.slate_title)
                new_text = st.text_area("Edit Markdown + LaTeX", value=st.session_state.slate_content, height=300)
                if new_text != st.session_state.slate_content:
                    st.session_state.slate_content = new_text
                    st.session_state.last_pdf_bytes = build_pdf_bytes(st.session_state.slate_title, new_text)
                    persist_current_chat()
            else:
                if st.session_state.slate_content:
                    st.markdown(st.session_state.slate_content)
                else:
                    st.info("YN-12 Slate is empty! Ask YN-12 to create a formula sheet, essay, or notes.")

prompt = st.chat_input(
    "Ask YN-12 or upload notes, textbook pics, Pinterest inspo, or PDFs...",
    accept_file="multiple",
    file_type=["png", "jpg", "jpeg", "webp", "pdf", "txt", "md", "py"],
)

if prompt:
    user_text = prompt.text.strip()
    uploaded_files = prompt.files or []
    if not user_text and uploaded_files:
        user_text = "Carefully analyze the uploaded file(s). If it's a Math, Physics, or Chemistry question, transcribe it first and solve it step-by-step!"

    local_parts = []
    user_display_images = []
    attached_names = []

    for f in uploaded_files:
        raw = f.getvalue()
        attached_names.append(f.name)
        if f.type.startswith("image/"):
            orig_bytes, enhanced_bytes = prepare_uploaded_image(raw)
            st.session_state.latest_image_bytes = orig_bytes
            user_display_images.append({"bytes": orig_bytes, "caption": f"📎 {f.name}"})
            local_parts.append({"image": base64.b64encode(enhanced_bytes).decode("utf-8")})
        elif f.type == "application/pdf":
            try:
                pdf_text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
                local_parts.append(f"\n[Extracted text from PDF '{f.name}']:\n{pdf_text[:50000]}\n")
            except Exception as pdf_error:
                local_parts.append(f"Could not extract text from PDF '{f.name}': {pdf_error}")
        else:
            text_data = raw.decode("utf-8", errors="ignore")[:15000]
            local_parts.append(f"\n[Uploaded file '{f.name}']:\n{text_data}\n")

    local_parts.append(user_text)
    display_msg = user_text
    if attached_names and not user_display_images:
        display_msg = f"📎 *Attached: {', '.join(attached_names)}*\n\n{user_text}"

    st.session_state.messages.append({"role": "user", "content": display_msg, "images": user_display_images})
    st.session_state.tools_used = []
    st.session_state.turn_images = []
    st.session_state.turn_videos = []
    
    with st.spinner("YN-12 is thinking locally..."):
        try:
            response = st.session_state.agent.send_message(local_parts)
            reply = response.text or "Done!"
        except Exception as e:
            # Let direct media requests work even when the optional local Ollama server is offline.
            media_text = user_text.strip()
            wants_video = bool(re.search(r"\b(video|animation|animate|mp4)\b", media_text, re.I))
            wants_image = bool(re.search(r"\b(image|picture|photo|illustration|wallpaper|artwork)\b", media_text, re.I))
            if wants_video:
                reply = generate_video(media_text)
            elif wants_image:
                reply = generate_image(media_text)
            else:
                reply = f"⚠️ Oops, hit a small bump: {e}"

    st.session_state.messages.append({
        "role": "assistant",
        "content": reply,
        "tools": list(st.session_state.tools_used),
        "images": list(st.session_state.turn_images),
        "videos": list(st.session_state.turn_videos),
    })
    persist_current_chat()
    st.rerun()
