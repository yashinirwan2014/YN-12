import base64
import datetime
import json
import os
import re
import tempfile
import urllib.parse
import urllib.request

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image
from fpdf import FPDF
import pypandoc
import streamlit as st
from ddgs import DDGS
from google import genai
from google.genai import types

st.set_page_config(page_title="YN-12", page_icon="⚡", layout="wide")

if "GEMINI_API_KEY" not in st.secrets:
    st.error("⚠️ Missing GEMINI_API_KEY in Streamlit Secrets!")
    st.stop()

client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])

# Initialize state
defaults = {
    "messages": [],
    "tools_used": [],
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
# DOCUMENT & LATEX BUILDERS
# ==========================================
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
        pypandoc.convert_text(
            full_md,
            "docx",
            format="markdown+tex_math_dollars",
            outputfile=tmp_docx,
        )
        with open(tmp_docx, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(tmp_docx):
            os.remove(tmp_docx)

def push_to_google_docs(title: str, markdown_content: str) -> str:
    """Uploads converted docx to Google Drive via Apps Script and returns live Google Doc URL."""
    url = st.secrets.get("APPS_SCRIPT_URL", "")
    secret = st.secrets.get("DRIVE_SECRET", "")
    if not url or not secret:
        return "ERROR: Google Drive bridge is not connected yet (add APPS_SCRIPT_URL and DRIVE_SECRET in Secrets)."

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

# ==========================================
# YN-12'S CUSTOM TOOLS
# ==========================================
def get_current_time() -> str:
    """Returns the current date and time in IST (India Standard Time)."""
    st.session_state.tools_used.append("🕒 Time")
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    return datetime.datetime.now(ist).strftime("%A, %B %d, %Y at %I:%M:%S %p IST")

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
    """Opens or updates the live split-screen YN-12 Slate document workspace!
    Use this whenever the user asks for study sheets, formula sheets, essays, notes, reports,
    or asks to draft/edit a document or PDF. Supports full Markdown and LaTeX ($...$ and $$...$$).
    """
    st.session_state.tools_used.append(f"📋 YN-12 Slate ({title})")
    st.session_state.slate_open = True
    st.session_state.slate_title = title
    st.session_state.slate_content = markdown_content
    st.session_state.last_pdf_bytes = build_pdf_bytes(title, markdown_content)
    st.session_state.last_doc_url = ""
    return f"Opened '{title}' inside YN-12 Slate! A downloadable PDF is also ready on the Slate."

def export_slate_to_google_docs() -> str:
    """Exports the current YN-12 Slate document straight into the user's Google Drive as a real Google Doc with LaTeX equations."""
    st.session_state.tools_used.append("📘 Google Docs Export")
    if not st.session_state.slate_content.strip():
        return "YN-12 Slate is empty! First draft a document with open_slate."
    res = push_to_google_docs(st.session_state.slate_title, st.session_state.slate_content)
    if res.startswith("http"):
        st.session_state.last_doc_url = res
        return f"Created real Google Doc! Share this clickable link with the user: {res}"
    return res

def create_agent():
    return client.chats.create(
        model="gemini-3.5-flash-lite",
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are YN-12, a smart, original AI agent built by a 12th grader. "
                "When the user asks for study guides, formula sheets, notes, essays, or PDFs, "
                "ALWAYS call `open_slate` to display it in their live YN-12 Slate workspace (use clean Markdown + LaTeX "
                "with $...$ inline and $$...$$ on separate lines for display formulas, and \\mathrm{...} instead of \\text{...}). "
                "If they ask to send/export it to Google Docs, call `export_slate_to_google_docs`!"
            ),
            tools=[
                get_current_time,
                calculate_math,
                search_wikipedia,
                search_web,
                open_slate,
                export_slate_to_google_docs,
            ],
        ),
    )

if "agent" not in st.session_state:
    st.session_state.agent = create_agent()

# ==========================================
# TOP BAR
# ==========================================
top1, top2, top3 = st.columns([5, 1.5, 1.5])
with top1:
    st.title("⚡ YN-12")
with top2:
    if st.button("📋 Toggle Slate", use_container_width=True):
        st.session_state.slate_open = not st.session_state.slate_open
        st.rerun()
with top3:
    if st.button("🗑️ New Chat", use_container_width=True):
        st.session_state.messages = []
        st.session_state.agent = create_agent()
        st.session_state.slate_open = False
        st.session_state.slate_content = ""
        st.session_state.last_doc_url = ""
        st.session_state.last_pdf_bytes = None
        st.rerun()

# ==========================================
# SPLIT-SCREEN WORKSPACE (CHAT + YN-12 SLATE)
# ==========================================
if st.session_state.slate_open:
    col_chat, col_slate = st.columns([1, 1.15], gap="medium")
else:
    col_chat = st.container()
    col_slate = None

with col_chat:
    chat_box = st.container(height=520, border=True) if st.session_state.slate_open else st.container()
    with chat_box:
        if not st.session_state.messages:
            st.caption("Ask YN-12 anything—search the web, solve math, or draft LaTeX docs in **YN-12 Slate**!")
        for msg in st.session_state.messages:
            with st.chat_message(msg["role"]):
                if msg.get("tools"):
                    st.caption(f"🛠️ Used: {', '.join(msg['tools'])}")
                st.markdown(msg["content"])

if col_slate is not None:
    with col_slate:
        with st.container(height=520, border=True):
            h1, h2 = st.columns([3, 1])
            with h1:
                st.subheader(f"📋 {st.session_state.slate_title}")
            with h2:
                st.session_state.slate_edit = st.toggle("✏️ Edit", value=st.session_state.slate_edit)

            # 1-Click Action Buttons!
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
                    st.download_button("⬇️ .docx", data=docx_data, file_name=safe_docx, use_container_width=True)

            if st.session_state.last_doc_url:
                st.success(f"✅ Live Google Doc ready! [**Open in Google Docs ↗**]({st.session_state.last_doc_url})")

            st.divider()

            if st.session_state.slate_edit:
                st.session_state.slate_title = st.text_input("Title", value=st.session_state.slate_title)
                new_text = st.text_area("Edit Markdown + LaTeX", value=st.session_state.slate_content, height=300)
                if new_text != st.session_state.slate_content:
                    st.session_state.slate_content = new_text
                    st.session_state.last_pdf_bytes = build_pdf_bytes(st.session_state.slate_title, new_text)
            else:
                if st.session_state.slate_content:
                    st.markdown(st.session_state.slate_content)
                else:
                    st.info("YN-12 Slate is empty! Ask YN-12 to create a formula sheet, essay, or notes.")

# ==========================================
# BOTTOM CHAT INPUT
# ==========================================
if prompt := st.chat_input("Ask YN-12 to research, solve math, or draft in YN-12 Slate..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    st.session_state.tools_used = []
    with st.spinner("YN-12 is working..."):
        try:
            response = st.session_state.agent.send_message(prompt)
            reply = response.text or "Done!"
        except Exception as e:
            reply = f"⚠️ Oops, hit a small bump: {e}"
    st.session_state.messages.append({
        "role": "assistant",
        "content": reply,
        "tools": list(st.session_state.tools_used),
    })
    st.rerun()
