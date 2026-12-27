from __future__ import annotations

import ast
import base64
import datetime
import io
import json
import os
import re
import ssl
import tempfile
import time
import urllib.parse
import urllib.request
from typing import Any

from ddgs import DDGS
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pypdf import PdfReader
from fpdf import FPDF
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from gradio_client import Client, handle_file


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _ist_now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))


def _tool_schema(fn):
    import inspect
    properties, required = {}, []
    for name, param in inspect.signature(fn).parameters.items():
        annotation = param.annotation
        kind = "integer" if annotation is int else "number" if annotation is float else "boolean" if annotation is bool else "string"
        properties[name] = {"type": kind}
        if param.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "function", "function": {"name": fn.__name__, "description": inspect.getdoc(fn) or fn.__name__, "parameters": {"type": "object", "properties": properties, "required": required}}}


def _safe_math(expression: str) -> str:
    if len(expression) > 200:
        return "Math error: expression is too long."
    try:
        tree = ast.parse(expression, mode="eval")
        allowed = (ast.Expression, ast.Constant, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Load)
        if any(not isinstance(node, allowed) for node in ast.walk(tree)):
            return "Error: only basic arithmetic operators and numbers are allowed."
        if any(isinstance(node, ast.Constant) and (type(node.value) not in (int, float) or abs(node.value) > 10**100) for node in ast.walk(tree)):
            return "Error: only finite numeric constants are allowed."
        if any(isinstance(node, ast.Pow) for node in ast.walk(tree)):
            exponent = tree.body.right if isinstance(tree.body, ast.BinOp) and isinstance(tree.body.op, ast.Pow) else None
            if exponent is None or not isinstance(exponent, ast.Constant) or abs(exponent.value) > 100:
                return "Error: exponent is too large."
        value = eval(compile(tree, "<math>", "eval"), {"__builtins__": {}}, {})
        return str(value)
    except Exception as error:
        return f"Math error: {error}"


def _clean_inline_math(text: str) -> str:
    slash = chr(92)
    replacements = {
        slash + "alpha": "α", slash + "beta": "β", slash + "gamma": "γ", slash + "delta": "δ",
        slash + "Delta": "Δ", slash + "theta": "θ", slash + "lambda": "λ", slash + "mu": "μ",
        slash + "pi": "π", slash + "rho": "ρ", slash + "sigma": "σ", slash + "phi": "φ",
        slash + "omega": "ω", slash + "Omega": "Ω", slash + "times": "×", slash + "cdot": "·",
        slash + "pm": "±", slash + "approx": "≈", slash + "neq": "≠", slash + "leq": "≤",
        slash + "geq": "≥", slash + "infty": "∞", slash + "rightarrow": "→", slash + "to": "→",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return text.replace("^\\circ", "°").replace("^2", "²").replace("^3", "³")


def build_pdf_bytes(title: str, markdown_content: str) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    font_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    regular = os.path.join(font_dir, "DejaVuSans.ttf")
    bold = os.path.join(font_dir, "DejaVuSans-Bold.ttf")
    if os.path.exists(regular):
        pdf.add_font("DejaVu", "", regular)
        pdf.add_font("DejaVu", "B", bold)
        family = "DejaVu"
    else:
        family = "Arial"
    pdf.set_font(family, "B", 18)
    pdf.multi_cell(0, 10, title)
    pdf.ln(3)
    parts = re.split(chr(92) + "$" + chr(92) + "$(.*?)" + chr(92) + "$" + chr(92) + "$", markdown_content, flags=re.DOTALL)
    temporary = []
    try:
        for index, part in enumerate(parts):
            if index % 2:
                path = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
                temporary.append(path)
                expr = part.strip().replace(chr(92) + "text{", chr(92) + "mathrm{")
                try:
                    fig = plt.figure(figsize=(0.01, 0.01))
                    fig.text(0, 0, f"${expr}$", fontsize=15)
                    fig.savefig(path, dpi=200, bbox_inches="tight", pad_inches=0.12, facecolor="white")
                    plt.close(fig)
                    with Image.open(path) as image:
                        width, height = image.size
                    width_mm = min((width / 200) * 25.4, 165)
                    if pdf.get_y() + width_mm * height / max(width, 1) + 6 > pdf.h - pdf.b_margin:
                        pdf.add_page()
                    pdf.image(path, x=(pdf.w - width_mm) / 2, w=width_mm)
                    pdf.ln(4)
                except Exception:
                    plt.close("all")
                    pdf.set_font(family, "", 10)
                    pdf.multi_cell(0, 6, part)
            else:
                for raw in part.splitlines():
                    line = _clean_inline_math(raw.strip()).replace("**", "")
                    if not line:
                        pdf.ln(3)
                    elif line.startswith("### "):
                        pdf.set_font(family, "B", 12); pdf.multi_cell(0, 7, line[4:])
                    elif line.startswith("## "):
                        pdf.set_font(family, "B", 14); pdf.multi_cell(0, 8, line[3:])
                    elif line.startswith("# "):
                        pdf.set_font(family, "B", 15); pdf.multi_cell(0, 9, line[2:])
                    elif line.startswith(("- ", "* ")):
                        pdf.set_font(family, "", 10); pdf.multi_cell(0, 6, "- " + line[2:])
                    else:
                        pdf.set_font(family, "", 10); pdf.multi_cell(0, 6, line)
        return bytes(pdf.output())
    finally:
        for path in temporary:
            try: os.remove(path)
            except OSError: pass


def build_docx_bytes(title: str, markdown_content: str) -> bytes:
    import pypandoc
    path = tempfile.NamedTemporaryFile(suffix=".docx", delete=False).name
    try:
        pypandoc.convert_text(f"# {title}\n\n{markdown_content}", "docx", format="markdown+tex_math_dollars", outputfile=path, extra_args=["--standalone"])
        with open(path, "rb") as handle:
            return handle.read()
    finally:
        try: os.remove(path)
        except OSError: pass


class YN12Agent:
    def __init__(self, root: dict, email: str, chat_id: str, messages: list[dict], slate_title: str = "Untitled Document", slate_content: str = ""):
        self.root = root
        self.email = email
        self.vault = root["users"][email].setdefault("vault", {"memories": [], "chats": {}})
        self.chat_id = chat_id
        self.messages = messages
        self.slate_title = slate_title
        self.slate_content = slate_content
        self.images: list[dict] = []
        self.videos: list[dict] = []
        self.tools_used: list[str] = []
        self.workflow_image = None
        self.workflow_video = None
        self.functions = [
            self.get_current_time, self.calculate_math, self.search_wikipedia, self.search_web,
            self.open_slate, self.export_slate_to_google_docs, self.generate_image,
            self.generate_similar_image, self.generate_video, self.save_memory, self.search_past_chats,
        ]
        self.tools = [_tool_schema(fn) for fn in self.functions]
        self.tool_map = {fn.__name__: fn for fn in self.functions}

    def get_current_time(self) -> str:
        """Returns the current date and time in IST."""
        self.tools_used.append("🕒 Time")
        return _ist_now().strftime("%A, %B %d, %Y at %I:%M:%S %p IST")

    def calculate_math(self, expression: str) -> str:
        """Evaluates a basic arithmetic expression accurately."""
        self.tools_used.append("🧮 Math")
        return _safe_math(expression)

    def search_wikipedia(self, topic: str) -> str:
        """Searches Wikipedia for encyclopedic facts and summaries."""
        self.tools_used.append(f"📚 Wikipedia ({topic})")
        headers = {"User-Agent": "YN12-Agent/1.0"}
        try:
            search_url = "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch=" + urllib.parse.quote(topic) + "&format=json&srlimit=1"
            with urllib.request.urlopen(urllib.request.Request(search_url, headers=headers), timeout=10) as response:
                hits = json.loads(response.read().decode()).get("query", {}).get("search", [])
            if not hits: return f"No Wikipedia page found for '{topic}'."
            title = hits[0]["title"].replace(" ", "_")
            page_url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title)
            with urllib.request.urlopen(urllib.request.Request(page_url, headers=headers), timeout=10) as response:
                page = json.loads(response.read().decode())
            return f"Title: {page.get('title', title)}\nSummary: {page.get('extract', '')}\nLink: {page.get('content_urls', {}).get('desktop', {}).get('page', '')}"
        except Exception as error:
            return f"Wikipedia error: {error}"

    def search_web(self, query: str) -> str:
        """Searches the live internet for recent news, facts, or web information."""
        self.tools_used.append(f"🌐 Web ({query})")
        try:
            results = DDGS().text(query, max_results=5)
            if not results: return "No web results found."
            return "\n\n".join(f"- {item.get('title','')}\n  {item.get('body','')}\n  {item.get('href','')}" for item in results)
        except Exception as error:
            return f"Web search error: {error}"

    def open_slate(self, title: str, markdown_content: str) -> str:
        """Opens or updates the YN-12 Slate document workspace with Markdown and LaTeX."""
        self.tools_used.append(f"📋 YN-12 Slate ({title})")
        self.slate_title = title[:200]
        self.slate_content = markdown_content[:200000]
        return f"Opened '{self.slate_title}' inside YN-12 Slate. The document is ready to edit and export."

    def export_slate_to_google_docs(self) -> str:
        """Exports the current YN-12 Slate document into the user's Google Drive as a Google Doc."""
        self.tools_used.append("📘 Google Docs Export")
        if not self.slate_content.strip(): return "YN-12 Slate is empty. Create a document first."
        url, secret = _env("APPS_SCRIPT_URL"), _env("DRIVE_SECRET")
        if not url or not secret: return "Google Docs export is not configured on the YN-12 server."
        payload = json.dumps({"secret": secret, "title": self.slate_title, "docx_base64": base64.b64encode(build_docx_bytes(self.slate_title, self.slate_content)).decode()}).encode()
        request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                result = json.loads(response.read().decode())
            return f"Created live Google Doc: {result['url']}" if result.get("url") else f"Google Docs export failed: {result.get('error', 'Unknown error')}"
        except Exception as error:
            return f"Google Docs export failed: {error}"

    def _cloudflare_image(self, prompt: str) -> bytes:
        account, token = _env("CF_ACCOUNT_ID"), _env("CF_API_TOKEN")
        if not account or not token: raise RuntimeError("Cloudflare image generation is not configured.")
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        body = json.dumps({"prompt": prompt[:2048], "steps": 8}).encode()
        request = urllib.request.Request(url, data=body, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=180) as response:
            result = json.loads(response.read().decode())
        image = result.get("result", {}).get("image") if result.get("success") else None
        if not image: raise RuntimeError(str(result.get("errors") or "Cloudflare returned no image."))
        return base64.b64decode(image)

    def generate_image(self, detailed_prompt: str, aspect_ratio: str = "square") -> str:
        """Generates a new image using Cloudflare FLUX."""
        self.tools_used.append("🎨 YN-12 Vision (Cloudflare FLUX)")
        try:
            raw = self._cloudflare_image(detailed_prompt)
            self.images.append({"b64": base64.b64encode(raw).decode(), "caption": detailed_prompt[:140], "filename": "yn12_image.png", "mime": "image/png"})
            return "Image generated successfully and attached to the response."
        except Exception as error:
            return f"Image generation failed: {error}"

    def generate_similar_image(self, instruction_and_style_prompt: str) -> str:
        """Creates a prompt-guided image variation using Cloudflare FLUX."""
        self.tools_used.append("🖼️ YN-12 Style-Match (Cloudflare FLUX)")
        result = self.generate_image(instruction_and_style_prompt)
        if "successfully" in result:
            return "Image variation generated. FLUX follows the written prompt and is not pixel-level reference editing."
        return result

    def _wan_video(self, image_bytes: bytes, prompt: str) -> bytes:
        space = _env("HF_VIDEO_SPACE", "zerogpu-aoti/wan2-2-fp8da-aoti-faster")
        token = _env("HF_TOKEN")
        client = Client(space, token=token or None, verbose=False)
        path = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
        try:
            with open(path, "wb") as handle: handle.write(image_bytes)
            job = client.submit(input_image=handle_file(path), prompt=prompt[:2000], steps=4, duration_seconds=2.0, guidance_scale=1.0, guidance_scale_2=1.0, seed=42, randomize_seed=True, api_name="/generate_video")
            result = job.result()
        finally:
            try: os.remove(path)
            except OSError: pass
        item = result[0] if isinstance(result, (tuple, list)) else result
        if isinstance(item, dict):
            local_path, remote_url = item.get("path"), item.get("url")
            if local_path and os.path.isfile(local_path):
                with open(local_path, "rb") as handle: data = handle.read()
            elif remote_url:
                with urllib.request.urlopen(remote_url, timeout=180) as response: data = response.read()
            else: raise RuntimeError("Wan 2.2 returned an unrecognized result.")
        elif isinstance(item, str) and os.path.isfile(item):
            with open(item, "rb") as handle: data = handle.read()
        elif isinstance(item, str) and item.startswith(("https://", "http://")):
            with urllib.request.urlopen(item, timeout=180) as response: data = response.read()
        else: raise RuntimeError("Wan 2.2 returned an unrecognized result.")
        if not data: raise RuntimeError("Wan 2.2 returned an empty video.")
        return data

    def generate_video(self, scene_prompt: str) -> str:
        """Generates a short MP4 using the public Hugging Face Wan 2.2 ZeroGPU Space."""
        self.tools_used.append("🎬 YN-12 Motion (Hugging Face Wan 2.2)")
        try:
            image = None
            for item in reversed(self.images):
                image = base64.b64decode(item["b64"]); break
            if image is None:
                for message in reversed(self.messages):
                    for item in reversed(message.get("images", [])):
                        if item.get("b64"):
                            image = base64.b64decode(item["b64"]); break
                    if image: break
            created = False
            if image is None:
                image = self._cloudflare_image("Cinematic opening frame for this short video: " + scene_prompt[:1400] + ". No text.")
                self.images.append({"b64": base64.b64encode(image).decode(), "caption": "Starting frame for Wan 2.2 video", "filename": "yn12_video_frame.png", "mime": "image/png"})
                created = True
            video = self._wan_video(image, scene_prompt)
            self.videos.append({"b64": base64.b64encode(video).decode(), "caption": scene_prompt[:120], "filename": "yn12_video.mp4", "mime": "video/mp4"})
            return "Video generated with Wan 2.2" + (" using a FLUX starting frame." if created else " from your reference image.")
        except Exception as error:
            return f"Hugging Face Wan 2.2 video generation failed: {error}"

    def save_memory(self, fact: str) -> str:
        """Saves an important fact or preference to the user's permanent YN-12 memory."""
        self.tools_used.append("🧠 Saved Memory")
        fact = fact.strip()[:2000]
        if fact and fact not in self.vault["memories"]:
            self.vault["memories"].append(fact)
        return f"Remembered: {fact}"

    def search_past_chats(self, keyword: str = "") -> str:
        """Searches the user's saved previous conversations."""
        self.tools_used.append(f"🔎 Past Chats ({keyword or 'recent'})")
        kw = keyword.lower().strip()
        matches = []
        for cid, chat in reversed(list(self.vault.get("chats", {}).items())):
            if cid == self.chat_id: continue
            messages = chat.get("messages", [])
            convo = "\n".join(f"{m.get('role','').upper()}: {m.get('content','')}" for m in messages)
            if not kw or kw in chat.get("title", "").lower() or kw in convo.lower():
                matches.append(f"### {chat.get('title','Chat')} ({chat.get('updated','')})\n{convo[:2500]}")
            if len(matches) == 3: break
        return "\n\n---\n\n".join(matches) if matches else f"No past chats matched '{keyword}'."

    def ask(self, prompt: str, attachments: list[dict]) -> dict:
        memories = self.vault.get("memories", [])
        recent = [f"- {chat.get('title','Chat')} ({chat.get('updated','')})" for chat in list(self.vault.get("chats", {}).values())[-8:]]
        system = (
            "You are YN-12, a helpful multimodal AI assistant. Use tools when useful.\n"
            + "USER MEMORY:\n" + ("\n".join("- " + m for m in memories) or "None") + "\n"
            + "RECENT SAVED CHATS:\n" + ("\n".join(recent) or "None") + "\n"
            + "Call save_memory when asked to remember. Use search_past_chats for prior conversation questions. "
            "Use image/video tools for media requests and never claim success unless the tool succeeds. "
            "Use open_slate to create documents. Keep answers clear and accurate."
        )
        history = [{"role": "system", "content": system}]
        for item in self.messages[-40:]:
            role = item.get("role")
            if role in ("user", "assistant") and item.get("content"):
                history.append({"role": role, "content": item["content"]})
        user_content = prompt
        images = []
        for item in attachments:
            name = str(item.get("name", "attachment"))[:160]
            mime = str(item.get("mime", "application/octet-stream"))
            raw = base64.b64decode(item.get("b64", ""), validate=True)
            if len(raw) > 8 * 1024 * 1024: raise ValueError(f"{name} exceeds the 8 MB upload limit.")
            if mime.startswith("image/"):
                image = Image.open(io.BytesIO(raw))
                if image.width * image.height > 25_000_000:
                    raise ValueError(f"{name} is too large to process safely.")
                image = ImageOps.exif_transpose(image).convert("RGB")
                original = io.BytesIO(); image.save(original, format="PNG")
                scan = image.copy()
                if scan.width < 1400:
                    scale = 1400 / max(scan.width, 1)
                    scan = scan.resize((int(scan.width * scale), int(scan.height * scale)), Image.Resampling.LANCZOS)
                scan = ImageOps.autocontrast(scan, cutoff=1)
                scan = ImageEnhance.Contrast(scan).enhance(1.25)
                scan = scan.filter(ImageFilter.UnsharpMask(radius=1.5, percent=135, threshold=3))
                encoded = base64.b64encode(self._png_bytes(scan)).decode()
                images.append(encoded)
                self._pending_user_images.append({"b64": base64.b64encode(original.getvalue()).decode(), "caption": name, "filename": name, "mime": "image/png"})
            elif mime == "application/pdf" or name.lower().endswith(".pdf"):
                try:
                    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
                    user_content += f"\n\n[Extracted PDF: {name}]\n{text[:50000]}"
                except Exception as error:
                    user_content += f"\n\n[Could not extract PDF '{name}': {str(error)[:250]}]"
            elif mime.startswith("text/") or name.lower().endswith((".txt", ".md", ".py", ".json", ".csv", ".html", ".css", ".js")):
                user_content += f"\n\n[Uploaded file: {name}]\n{raw.decode('utf-8', errors='replace')[:20000]}"
            else:
                user_content += f"\n\n[Attached file: {name}; unsupported for text extraction]"
        user_message = {"role": "user", "content": user_content}
        if images: user_message["images"] = images
        history.append(user_message)
        base = _env("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
        model = _env("OLLAMA_MODEL", "qwen3-vl:8b")
        api_key = _env("OLLAMA_API_KEY")
        parsed = urllib.parse.urlparse(base)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise RuntimeError("Set a valid OLLAMA_BASE_URL on the API server.")
        if api_key and parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1"):
            raise RuntimeError("Remote Ollama endpoints with an API key must use HTTPS.")
        for _ in range(8):
            payload = {"model": model, "messages": history, "tools": self.tools, "stream": False, "options": {"temperature": 0.6}}
            headers = {"Content-Type": "application/json"}
            if api_key: headers["Authorization"] = f"Bearer {api_key}"
            request = urllib.request.Request(f"{base}/api/chat", data=json.dumps(payload).encode(), headers=headers)
            with urllib.request.urlopen(request, timeout=600) as response:
                result = json.loads(response.read().decode())
            message = result.get("message", {})
            history.append(message)
            calls = message.get("tool_calls", [])
            if not calls:
                reply = message.get("content", "")
                self.messages.append({"role": "user", "content": prompt, "images": self._pending_user_images})
                self.messages.append({"role": "assistant", "content": reply, "tools": self.tools_used, "images": self.images, "videos": self.videos})
                return {"reply": reply, "tools": self.tools_used, "images": self.images, "videos": self.videos, "slate_title": self.slate_title, "slate_content": self.slate_content, "messages": self.messages}
            for call in calls:
                function = call.get("function", {})
                name, args = function.get("name", ""), function.get("arguments", {}) or {}
                target = self.tool_map.get(name)
                try:
                    output = str(target(**args)) if target else f"Tool not found: {name}"
                except Exception as error:
                    output = f"Tool error: {error}"
                history.append({"role": "tool", "tool_name": name, "content": output})
        raise RuntimeError("Local model exceeded the tool-call limit for one turn.")

    def _png_bytes(self, image: Image.Image) -> bytes:
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()

    def run(self, prompt: str, attachments: list[dict]) -> dict:
        self._pending_user_images = []
        self.images = []
        self.videos = []
        self.tools_used = []
        return self.ask(prompt, attachments)
