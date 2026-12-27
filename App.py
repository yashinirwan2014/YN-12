import base64
import datetime
import io
import json
import os
import re
import tempfile
import urllib.parse
import urllib.request

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from fpdf import FPDF
import pypandoc
import streamlit as st
from ddgs import DDGS
from google import genai
from google.genai import types
from huggingface_hub import InferenceClient

st.set_page_config(page_title="YN-12", page_icon="⚡", layout="wide")

if "GEMINI_API_KEY" not in st.secrets:
    st.error("⚠️ Missing GEMINI_API_KEY in Streamlit Secrets!")
    st.stop()

client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])

def ist_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))

# ==========================================
# PERMANENT GOOGLE DRIVE VAULT (CHATS + MEMORY)
# ==========================================
def load_vault() -> dict:
    url = st.secrets.get("APPS_SCRIPT_URL", "")
    secret = st.secrets.get("DRIVE_SECRET", "")
    if url and secret:
        try:
            payload = json.dumps({"secret": secret, "action": "load_vault"}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict):
                    data.setdefault("memories", [])
                    data.setdefault("chats", {})
                    return data
        except Exception:
            pass
    return {"memories": [], "chats": {}}

def save_vault(vault: dict):
    url = st.secrets.get("APPS_SCRIPT_URL", "")
    secret = st.secrets.get("DRIVE_SECRET", "")
    if not url or not secret:
        return
    try:
        payload = json.dumps({
            "secret": secret,
            "action": "save_vault",
            "vault_json": json.dumps(vault),
        }).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
    except Exception:
        pass

def persist_current_chat():
    msgs = st.session_state.messages
    if not msgs:
        return
    cid = st.session_state.current_chat_id
    first_user = next((m["content"] for m in msgs if m["role"] == "user" and m.get("content")), "Saved Chat")
    clean_title = re.sub(r'\s+', ' ', first_user).strip()[:42]
    clean_msgs = [
        {"role": m["role"], "content": m.get("content", ""), "tools": m.get("tools", [])}
        for m in msgs
    ]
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

if "vault" not in st.session_state:
    st.session_state.vault = load_vault()

defaults = {
    "current_chat_id": f"chat_{ist_now().strftime('%Y%m%d_%H%M%S')}",
    "messages": [],
    "tools_used": [],
    "turn_images": [],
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

def generate_image(detailed_prompt: str, aspect_ratio: str = "square") -> str:
    """Generates an HD AI image from scratch using FLUX.1-schnell."""
    st.session_state.tools_used.append("🎨 YN-12 Vision (FLUX.1)")
    hf_token = st.secrets.get("HF_TOKEN", "")
    if not hf_token:
        return "Missing HF_TOKEN in Streamlit Secrets!"
    dims = {"square": (1024, 1024), "landscape": (1024, 576), "portrait": (576, 1024)}
    w, h = dims.get(aspect_ratio.lower(), (1024, 1024))
    try:
        hf_client = InferenceClient(api_key=hf_token)
        try:
            img = hf_client.text_to_image(detailed_prompt, model="black-forest-labs/FLUX.1-schnell", width=w, height=h)
        except Exception:
            img = hf_client.text_to_image(detailed_prompt, model="black-forest-labs/FLUX.1-schnell")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        st.session_state.turn_images.append({
            "bytes": buf.getvalue(),
            "caption": detailed_prompt[:140] + ("..." if len(detailed_prompt) > 140 else ""),
            "filename": f"yn12_art_{len(st.session_state.messages)}.png",
        })
        return "Image generated and displayed to the user!"
    except Exception as e:
        return f"Image generation failed: {e}"

def generate_similar_image(instruction_and_style_prompt: str) -> str:
    """Generates a new image inspired by the user's most recently uploaded reference photo."""
    st.session_state.tools_used.append("🖼️ Style-Match (Ref -> FLUX)")
    hf_token = st.secrets.get("HF_TOKEN", "")
    ref_bytes = st.session_state.get("latest_image_bytes")
    if not hf_token:
        return "Missing HF_TOKEN in Streamlit Secrets!"
    if not ref_bytes:
        return generate_image(instruction_and_style_prompt)
    hf_client = InferenceClient(api_key=hf_token)
    try:
        img = hf_client.image_to_image(ref_bytes, prompt=instruction_and_style_prompt, model="black-forest-labs/FLUX.1-Kontext-dev")
        mode_note = "Image-to-Image (FLUX.1-Kontext)"
    except Exception:
        img = hf_client.text_to_image(instruction_and_style_prompt, model="black-forest-labs/FLUX.1-schnell")
        mode_note = "Style-Cloned (FLUX.1-schnell)"
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    st.session_state.turn_images.append({
        "bytes": buf.getvalue(),
        "caption": f"[{mode_note}] {instruction_and_style_prompt[:120]}",
        "filename": f"yn12_remix_{len(st.session_state.messages)}.png",
    })
    return f"Created inspired image via {mode_note} and displayed it!"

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

def create_agent(past_messages: list | None = None):
    memories = st.session_state.vault.get("memories", [])
    recent_titles = [
        f"- {c.get('title')} ({c.get('updated')})"
        for c in list(st.session_state.vault.get("chats", {}).values())[-8:]
    ]
    mem_block = "\n".join(f"- {m}" for m in memories) if memories else "None saved yet."
    chat_block = "\n".join(recent_titles) if recent_titles else "None yet."

    config = types.GenerateContentConfig(
        system_instruction=(
            "You are YN-12, an ultra-capable multimodal AI agent built by a 12th grader.\n"
            f"USER'S LONG-TERM MEMORY:\n{mem_block}\n\n"
            f"USER'S SAVED PAST CHATS:\n{chat_block}\n\n"
            "RULES:\n"
            "1. MEMORY & PAST CHATS: If the user tells you something important or says 'remember this', call `save_memory`. "
            "If they ask about a previous chat in a new chat, call `search_past_chats`!\n"
            "2. IMAGE SOLVING: Transcribe handwritten/textbook Math/Physics/Chem questions carefully first, then solve step-by-step with LaTeX.\n"
            "3. PINTEREST REMIX: Analyze the uploaded image style/lighting/composition and call `generate_similar_image`.\n"
            "4. TEXT-TO-IMAGE: Expand ideas into rich cinematic prompts and call `generate_image`.\n"
            "5. DOCUMENTS: Use `open_slate` for study sheets/PDFs and `export_slate_to_google_docs` for Google Docs.\n"
            "6. WEB RESEARCH: Use `search_web` or `search_wikipedia` for current facts."
        ),
        tools=[
            get_current_time,
            calculate_math,
            search_wikipedia,
            search_web,
            open_slate,
            export_slate_to_google_docs,
            generate_image,
            generate_similar_image,
            save_memory,
            search_past_chats,
        ],
    )
    history_contents = []
    if past_messages:
        for m in past_messages:
            txt = m.get("content", "").strip() or "[Attachment]"
            role = "user" if m["role"] == "user" else "model"
            if history_contents and history_contents[-1].role == role:
                continue
            history_contents.append(types.Content(role=role, parts=[types.Part.from_text(text=txt)]))
        if history_contents and history_contents[-1].role == "user":
            history_contents.pop()
    try:
        return client.chats.create(model="gemini-3.5-flash-lite", config=config, history=history_contents or None)
    except Exception:
        return client.chats.create(model="gemini-3.5-flash-lite", config=config)

if "agent" not in st.session_state:
    st.session_state.agent = create_agent()

with st.sidebar:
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
                    st.session_state.messages = list(cdata.get("messages", []))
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

top1, top2 = st.columns([5.5, 1.5])
with top1:
    st.title("⚡ YN-12")
with top2:
    if st.button("📋 Toggle Slate", use_container_width=True):
        st.session_state.slate_open = not st.session_state.slate_open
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

    gemini_parts = []
    user_display_images = []
    attached_names = []

    for f in uploaded_files:
        raw = f.getvalue()
        attached_names.append(f.name)
        if f.type.startswith("image/"):
            orig_bytes, enhanced_bytes = prepare_uploaded_image(raw)
            st.session_state.latest_image_bytes = orig_bytes
            user_display_images.append({"bytes": orig_bytes, "caption": f"📎 {f.name}"})
            gemini_parts.append(types.Part.from_bytes(data=enhanced_bytes, mime_type="image/png"))
        elif f.type == "application/pdf":
            gemini_parts.append(types.Part.from_bytes(data=raw, mime_type="application/pdf"))
        else:
            text_data = raw.decode("utf-8", errors="ignore")[:15000]
            gemini_parts.append(f"\n[Uploaded file '{f.name}']:\n{text_data}\n")

    gemini_parts.append(user_text)
    display_msg = user_text
    if attached_names and not user_display_images:
        display_msg = f"📎 *Attached: {', '.join(attached_names)}*\n\n{user_text}"

    st.session_state.messages.append({"role": "user", "content": display_msg, "images": user_display_images})
    st.session_state.tools_used = []
    st.session_state.turn_images = []

    with st.spinner("YN-12 is thinking..."):
        try:
            response = st.session_state.agent.send_message(gemini_parts)
            reply = response.text or "Done!"
        except Exception as e:
            reply = f"⚠️ Oops, hit a small bump: {e}"

    st.session_state.messages.append({
        "role": "assistant",
        "content": reply,
        "tools": list(st.session_state.tools_used),
        "images": list(st.session_state.turn_images),
    })
    persist_current_chat()
    st.rerun()
