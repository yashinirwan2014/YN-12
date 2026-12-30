"""Shared YN-12 backend services used by both the Streamlit and website interfaces.

The Streamlit UI and website API are adapters around these common services:
vault persistence, document export, media providers, tool execution, and
shared utility operations.
"""
import ast
import base64
import datetime
import io
import json
import os
import re
import smtplib
import ssl
import tempfile
import urllib.parse
import urllib.request
from email.message import EmailMessage

from ddgs import DDGS
from html.parser import HTMLParser
from gradio_client import Client, handle_file

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from fpdf import FPDF
import pypandoc





def current_time_ist() -> str:
    return datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    ).strftime("%A, %B %d, %Y at %I:%M:%S %p IST")


def safe_calculate_math(expression: str) -> str:
    if len(expression) > 200:
        return "Math error: expression is too long."
    try:
        tree = ast.parse(expression, mode="eval")
        allowed = (
            ast.Expression, ast.Constant, ast.BinOp, ast.UnaryOp, ast.Add,
            ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
            ast.USub, ast.UAdd, ast.Load,
        )
        if any(not isinstance(node, allowed) for node in ast.walk(tree)):
            return "Error: only basic arithmetic operators and numbers are allowed."
        if any(
            isinstance(node, ast.Constant)
            and (type(node.value) not in (int, float) or abs(node.value) > 10**100)
            for node in ast.walk(tree)
        ):
            return "Error: only finite numeric constants are allowed."
        if any(isinstance(node, ast.Pow) for node in ast.walk(tree)):
            exponent = tree.body.right if isinstance(tree.body, ast.BinOp) and isinstance(tree.body.op, ast.Pow) else None
            if exponent is None or not isinstance(exponent, ast.Constant) or abs(exponent.value) > 100:
                return "Error: exponent is too large."
        value = eval(compile(tree, "<math>", "eval"), {"__builtins__": {}}, {})
        return str(value)
    except Exception as error:
        return f"Math error: {error}"


def search_wikipedia_summary(topic: str) -> str:
    headers = {"User-Agent": "YN12-Agent/1.0"}
    try:
        search_url = (
            "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch="
            + urllib.parse.quote(topic) + "&format=json&srlimit=1"
        )
        with urllib.request.urlopen(urllib.request.Request(search_url, headers=headers), timeout=10) as response:
            hits = json.loads(response.read().decode("utf-8")).get("query", {}).get("search", [])
        if not hits:
            return f"No Wikipedia page found for '{topic}'."
        title = hits[0]["title"].replace(" ", "_")
        page_url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title)
        with urllib.request.urlopen(urllib.request.Request(page_url, headers=headers), timeout=10) as response:
            page = json.loads(response.read().decode("utf-8"))
        return (
            f"Title: {page.get('title', title)}\\nSummary: {page.get('extract', '')}\\n"
            f"Link: {page.get('content_urls', {}).get('desktop', {}).get('page', '')}"
        )
    except Exception as error:
        return f"Wikipedia error: {error}"


def search_web_results(query: str, max_results: int = 30, fetch_pages: int = 12) -> str:
    """Search broadly, inspect HTML/PDF sources, and return a source-led research bundle.

    Limits are adjustable by the agent but bounded to protect the free hosting instance.
    """
    from pypdf import PdfReader

    class TextExtractor(HTMLParser):
        SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header"}
        def __init__(self):
            super().__init__()
            self.parts = []
            self.skip_depth = 0
        def handle_starttag(self, tag, attrs):
            if tag in self.SKIP:
                self.skip_depth += 1
        def handle_endtag(self, tag):
            if tag in self.SKIP and self.skip_depth:
                self.skip_depth -= 1
        def handle_data(self, data):
            if not self.skip_depth:
                value = re.sub(r"\\s+", " ", data).strip()
                if value:
                    self.parts.append(value)

    try:
        max_results = max(5, min(int(max_results), 40))
        fetch_pages = max(0, min(int(fetch_pages), 15))
        results = list(DDGS().text(query, max_results=max_results))
        if not results:
            return "No web results found. Try a narrower query or alternate wording."
        output = [
            f"WEB RESEARCH QUERY: {query}",
            f"SEARCH RESULTS RETURNED: {len(results)} (requested maximum {max_results})",
            "SOURCE LEDGER: Each numbered source below has a title and URL. Search snippets are leads, not verified evidence."
        ]
        for index, item in enumerate(results, 1):
            title = item.get("title", "")
            snippet = item.get("body", "")
            url = item.get("href", "")
            output.append(f"\nSOURCE {index}: {title}\nURL: {url}\nSEARCH SNIPPET: {snippet}")
            if index > fetch_pages or not url.startswith(("https://", "http://")):
                continue
            try:
                request = urllib.request.Request(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; YN12Research/2.0)"},
                )
                with urllib.request.urlopen(request, timeout=12) as response:
                    content_type = response.headers.get("Content-Type", "").lower()
                    final_url = response.geturl()
                    if "application/pdf" in content_type or final_url.lower().split("?")[0].endswith(".pdf"):
                        raw = response.read(3_000_000)
                        try:
                            reader = PdfReader(io.BytesIO(raw))
                            page_count = len(reader.pages)
                            output.append(f"PDF SOURCE: {final_url}\nPDF PAGE COUNT: {page_count}")
                            page_budget = min(page_count, 60)
                            for page_no in range(page_budget):
                                page_text = reader.pages[page_no].extract_text() or ""
                                if page_text.strip():
                                    output.append(f"PDF PAGE {page_no + 1}: {page_text[:2500]}")
                            if page_count > page_budget:
                                output.append(f"PDF NOTE: inspected first {page_budget} of {page_count} pages in this search pass; retrieve remaining pages in targeted follow-up searches.")
                            if not any(line.startswith("PDF PAGE ") for line in output[-page_budget-1:]):
                                output.append("PDF WARNING: no extractable text; likely scanned and requires OCR.")
                        except Exception as pdf_error:
                            output.append("PDF EXTRACTION NOTE: " + str(pdf_error)[:180])
                    elif "text/html" in content_type or "application/xhtml" in content_type:
                        raw = response.read(1_500_000).decode("utf-8", errors="ignore")
                        parser = TextExtractor()
                        parser.feed(raw)
                        page_text = re.sub(r"\\s+", " ", " ".join(parser.parts)).strip()
                        if page_text:
                            output.append("PAGE EXTRACT: " + page_text[:8000])
                    else:
                        output.append("PAGE NOTE: source is not HTML or PDF; metadata/snippet retained.")
            except Exception as fetch_error:
                output.append("PAGE FETCH NOTE: " + str(fetch_error)[:180])
        output.append(
            "\nRESEARCH RULES: Verify dates, authors, paper/set labels and claims from the source itself. "
            "Prefer official/primary sources. Distinguish search snippets from inspected page text. "
            "Do not claim all PDF pages were inspected unless the page coverage says so. "
            "Disclose blocked, scanned, truncated or inaccessible sources and conflicting evidence."
        )
        return "\n".join(output)[:100000]
    except Exception as error:
        return f"Web search error: {error}"

def save_memory_in_vault(vault: dict, fact: str) -> str:
    fact = fact.strip()[:2000]
    memories = vault.setdefault("memories", [])
    if fact and fact not in memories:
        memories.append(fact)
    return f"Remembered: {fact}"


def search_chats_in_vault(vault: dict, current_chat_id: str, keyword: str = "") -> str:
    keyword_lower = keyword.lower().strip()
    matches = []
    for chat_id, chat in reversed(list(vault.get("chats", {}).items())):
        if chat_id == current_chat_id:
            continue
        messages = chat.get("messages", [])
        conversation = "\\n".join(
            f"{message.get('role', '').upper()}: {message.get('content', '')}"
            for message in messages
        )
        if (
            not keyword_lower
            or keyword_lower in chat.get("title", "").lower()
            or keyword_lower in conversation.lower()
        ):
            matches.append(
                f"### {chat.get('title', 'Chat')} ({chat.get('updated', '')})\\n{conversation[:2500]}"
            )
        if len(matches) == 3:
            break
    return "\\n\\n---\\n\\n".join(matches) if matches else f"No past chats matched '{keyword}'."


def run_ollama_tool_loop(
    messages: list[dict], model: str, base_url: str, api_key: str,
    tools: list[dict], tool_handler, max_calls: int = 8,
) -> tuple[list[dict], dict]:
    """Run YN-12's shared Ollama chat/tool-call loop for either interface."""
    base = str(base_url).rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Set a valid Ollama URL beginning with http:// or https://.")
    if api_key and parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("Use an HTTPS Ollama endpoint when OLLAMA_API_KEY is configured.")
    for _ in range(max_calls):
        payload = {
            "model": model, "messages": messages, "tools": tools,
            "stream": False, "options": {"temperature": 0.6},
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        request = urllib.request.Request(
            f"{base}/api/chat", data=json.dumps(payload).encode("utf-8"),
            headers=headers,
        )
        with urllib.request.urlopen(request, timeout=600) as response:
            result = json.loads(response.read().decode("utf-8"))
        message = result.get("message", {})
        messages.append(message)
        calls = message.get("tool_calls", [])
        if not calls:
            return messages, message
        for call in calls:
            function = call.get("function", {})
            name = function.get("name", "")
            args = function.get("arguments", {}) or {}
            try:
                output = str(tool_handler(name, args))
            except Exception as error:
                output = f"Tool error: {error}"
            messages.append({"role": "tool", "tool_name": name, "content": output})
    raise RuntimeError("Local model exceeded the tool-call limit for one turn.")


def run_cloudflare_chat_tool_loop(
    messages: list[dict], account_id: str, api_token: str,
    tools: list[dict], tool_handler, model: str = "@cf/google/gemma-4-26b-a4b-it",
    max_calls: int = 8, max_tokens: int = 4096,
) -> tuple[list[dict], dict]:
    """Run YN-12 chat and tool calls through Cloudflare Workers AI's OpenAI-compatible API."""
    if not account_id or not api_token:
        raise RuntimeError("Cloudflare chat is not configured. Check CF_ACCOUNT_ID and CF_API_TOKEN.")
    endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
    conversation = []
    for original in messages:
        item = {key: value for key, value in original.items() if key in ("role", "content", "tool_calls", "tool_call_id", "name")}
        if "images" in original and original.get("role") == "user":
            parts = [{"type": "text", "text": str(original.get("content", ""))}]
            for image_item in original.get("images", [])[:4]:
                if isinstance(image_item, str):
                    encoded, mime = image_item, "image/png"
                elif isinstance(image_item, dict):
                    encoded = image_item.get("b64", "")
                    mime = str(image_item.get("mime", "image/png"))
                else:
                    continue
                if encoded and mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}})
            item["content"] = parts
        if item.get("role") == "tool":
            item["role"] = "tool"
        conversation.append(item)
    for _ in range(max_calls):
        payload = {
            "model": model,
            "messages": conversation,
            "tools": tools,
            "tool_choice": "auto",
            "stream": False,
            "temperature": 0.6,
            "max_tokens": max(256, min(int(max_tokens), 8192)),
        }
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
        choices = result.get("choices") or []
        if not choices or not isinstance(choices[0].get("message"), dict):
            raise RuntimeError("Cloudflare Workers AI returned an empty chat response.")
        message = choices[0]["message"]
        conversation.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            return conversation, message
        for call in calls:
            function = call.get("function") or {}
            name = function.get("name", "")
            raw_args = function.get("arguments", {}) or {}
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                if not isinstance(args, dict):
                    raise ValueError("Tool arguments must be an object.")
                output = str(tool_handler(name, args))
            except Exception as error:
                output = f"Tool error: {error}"
            conversation.append({
                "role": "tool",
                "tool_call_id": call.get("id", ""),
                "name": name,
                "content": output,
            })
    # Synthesize the evidence already collected when the bounded tool budget is used.
    # This final pass has tools disabled, so it cannot start another tool cycle.
    payload = {
        "model": model,
        "messages": conversation + [{
            "role": "system",
            "content": (
                "Tool-use budget reached. Answer the user's request now using the "
                "evidence already collected. Do not request or claim additional tool calls. "
                "Clearly disclose any research or verification gaps."
            ),
        }],
        "tool_choice": "none",
        "stream": False,
        "temperature": 0.6,
        "max_tokens": max(256, min(int(max_tokens), 8192)),
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        result = json.loads(response.read().decode("utf-8"))
    choices = result.get("choices") or []
    if not choices or not isinstance(choices[0].get("message"), dict):
        raise RuntimeError("Cloudflare Workers AI returned an empty final response.")
    message = choices[0]["message"]
    conversation.append(message)
    return conversation, message


def send_signup_confirmation(name: str, recipient: str, config: dict) -> tuple[bool, str]:
    """Send YN-12's account-created email using explicit SMTP configuration."""
    required = ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL")
    missing = [key for key in required if not str(config.get(key, "")).strip()]
    if missing:
        return False, "Email sending is not configured."
    host = str(config.get("SMTP_HOST", "smtp.gmail.com")).strip()
    port = int(config.get("SMTP_PORT", 465))
    username = str(config.get("SMTP_USERNAME", "")).strip()
    password = str(config.get("SMTP_PASSWORD", "")).replace(" ", "").replace("\\n", "").strip()
    sender = str(config.get("SMTP_FROM_EMAIL", username)).strip()
    sender_name = str(config.get("SMTP_FROM_NAME", "YN-12")).strip()
    if sender.lower() != username.lower():
        return False, "SMTP_FROM_EMAIL should match SMTP_USERNAME for Gmail SMTP."
    message = EmailMessage()
    message["Subject"] = "Your YN-12 account has been created"
    message["From"] = f"{sender_name} <{sender}>"
    message["To"] = recipient
    message.set_content(
        f"Hi {name},\\n\\nYour YN-12 account was created successfully. "
        "You can now sign in using this email address and the password you chose during sign-up.\\n\\n"
        "If you did not create this account, you can ignore this email.\\n\\n— YN-12"
    )
    try:
        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=context, timeout=20) as server:
                server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(username, password)
                server.send_message(message)
        return True, "Confirmation email sent."
    except Exception as error:
        return False, f"Account created, but the confirmation email could not be sent: {error}"


def send_login_notification(name: str, recipient: str, config: dict, login_time: str) -> tuple[bool, str]:
    """Send a security notification after a successful YN-12 website login."""
    required = ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL")
    missing = [key for key in required if not str(config.get(key, "")).strip()]
    if missing:
        return False, "Email sending is not configured."
    host = str(config.get("SMTP_HOST", "smtp.gmail.com")).strip()
    port = int(config.get("SMTP_PORT", 465))
    username = str(config.get("SMTP_USERNAME", "")).strip()
    password = str(config.get("SMTP_PASSWORD", "")).replace(" ", "").replace("\\n", "").strip()
    sender = str(config.get("SMTP_FROM_EMAIL", username)).strip()
    sender_name = str(config.get("SMTP_FROM_NAME", "YN-12")).strip()
    if sender.lower() != username.lower():
        return False, "SMTP_FROM_EMAIL should match SMTP_USERNAME for Gmail SMTP."
    message = EmailMessage()
    message["Subject"] = "New sign-in to your YN-12 account"
    message["From"] = f"{sender_name} <{sender}>"
    message["To"] = recipient
    message.set_content(
        f"Hi {name},\\n\\nA successful sign-in to your YN-12 account was detected.\\n\\n"
        f"Time: {login_time}\\n\\n"
        "If this was you, no action is needed. If you do not recognize this sign-in, "
        "change your YN-12 password as soon as possible.\\n\\n— YN-12"
    )
    try:
        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=context, timeout=20) as server:
                server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(username, password)
                server.send_message(message)
        return True, "Login notification email sent."
    except Exception as error:
        return False, f"Login succeeded, but the notification email could not be sent: {error}"



def send_login_otp(name: str, recipient: str, config: dict, code: str) -> tuple[bool, str]:
    """Send a short-lived YN-12 login code through the existing Apps Script web app."""
    apps_script_url = str(config.get("APPS_SCRIPT_URL", "")).strip()
    drive_secret = str(config.get("DRIVE_SECRET", "")).strip()
    if not apps_script_url or not drive_secret:
        return False, "Apps Script email delivery is not configured."

    payload = json.dumps({
        "secret": drive_secret,
        "action": "send_login_otp",
        "name": name,
        "email": recipient,
        "code": code,
    }).encode("utf-8")
    request = urllib.request.Request(
        apps_script_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            result = json.loads(response.read().decode("utf-8"))
        if result.get("ok") is True:
            return True, "Verification code sent."
        return False, str(result.get("error", "Apps Script did not confirm email delivery."))
    except Exception as error:
        return False, f"Apps Script email delivery failed: {type(error).__name__}: {error}"



def export_google_doc(title: str, markdown_content: str, apps_script_url: str, drive_secret: str) -> str:
    """Export Slate through the original YN-12 Apps Script DOCX-to-Google-Docs bridge."""
    if not apps_script_url or not drive_secret:
        raise RuntimeError("Google Docs export is not configured.")
    docx_bytes = build_docx_bytes(title, markdown_content)
    payload = json.dumps({
        "secret": drive_secret,
        "title": title,
        "docx_base64": base64.b64encode(docx_bytes).decode("utf-8"),
    }).encode("utf-8")
    request = urllib.request.Request(apps_script_url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("url"):
        raise RuntimeError(result.get("error", "Google Docs export failed."))
    return result["url"]


def cloudflare_flux_image(prompt: str, account_id: str, api_token: str) -> bytes:
    """Generate an image using the original YN-12 Cloudflare FLUX configuration."""
    if not account_id or not api_token:
        raise RuntimeError("Cloudflare image generation is not configured.")
    endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    payload = json.dumps({"prompt": prompt[:2048], "steps": 8}).encode("utf-8")
    request = urllib.request.Request(endpoint, data=payload, headers={
        "Authorization": f"Bearer {api_token}", "Content-Type": "application/json"
    }, method="POST")
    with urllib.request.urlopen(request, timeout=180) as response:
        result = json.loads(response.read().decode("utf-8"))
    image = result.get("result", {}).get("image") if result.get("success") else None
    if not image:
        raise RuntimeError(str(result.get("errors") or result.get("messages") or "Cloudflare returned no image."))
    return base64.b64decode(image)


def wan22_image_to_video(image_bytes: bytes, prompt: str, space: str, token: str = "") -> bytes:
    """Run the original YN-12 Wan 2.2 public Space image-to-video workflow."""
    client = Client(space or "zerogpu-aoti/wan2-2-fp8da-aoti-faster", token=token or None, verbose=False)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as image_file:
        image_file.write(image_bytes)
        image_path = image_file.name
    try:
        job = client.submit(
            input_image=handle_file(image_path), prompt=prompt[:2000], steps=4,
            duration_seconds=2.0, guidance_scale=1.0, guidance_scale_2=1.0,
            seed=42, randomize_seed=True, api_name="/generate_video",
        )
        result = job.result()
    finally:
        try:
            os.remove(image_path)
        except OSError:
            pass
    item = result[0] if isinstance(result, (tuple, list)) else result
    if isinstance(item, dict):
        local_path, remote_url = item.get("path"), item.get("url")
        if local_path and os.path.isfile(local_path):
            with open(local_path, "rb") as handle:
                data = handle.read()
        elif remote_url:
            with urllib.request.urlopen(remote_url, timeout=180) as response:
                data = response.read()
        else:
            raise RuntimeError("Wan 2.2 returned an unrecognized video result.")
    elif isinstance(item, str) and os.path.isfile(item):
        with open(item, "rb") as handle:
            data = handle.read()
    elif isinstance(item, str) and item.startswith(("http://", "https://")):
        with urllib.request.urlopen(item, timeout=180) as response:
            data = response.read()
    else:
        raise RuntimeError("Wan 2.2 returned an unrecognized video result.")
    if not data:
        raise RuntimeError("Wan 2.2 returned an empty video.")
    return data


def load_vault_from_drive(apps_script_url: str, drive_secret: str) -> dict:
    """Load the original YN-12 root vault from the configured Google Apps Script."""
    if not apps_script_url or not drive_secret:
        raise RuntimeError("Google Drive vault is not configured.")
    payload = json.dumps({"secret": drive_secret, "action": "load_vault"}).encode("utf-8")
    request = urllib.request.Request(
        apps_script_url,
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Google Apps Script returned an unexpected vault response.")
    data.setdefault("memories", [])
    data.setdefault("chats", {})
    data.setdefault("users", {})
    return data


def save_vault_to_drive(vault: dict, apps_script_url: str, drive_secret: str) -> None:
    """Persist the original YN-12 root vault through Google Apps Script."""
    if not apps_script_url or not drive_secret:
        raise RuntimeError("Google Drive vault is not configured.")
    payload = json.dumps({
        "secret": drive_secret,
        "action": "save_vault",
        "vault_json": json.dumps(vault),
    }).encode("utf-8")
    request = urllib.request.Request(
        apps_script_url,
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        response.read()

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
    """Render Markdown study notes with bold text and inline/display LaTeX."""
    quick_mode = "<!-- YN12_QUICK_REVISION -->" in markdown_content
    markdown_content = markdown_content.replace("<!-- YN12_QUICK_REVISION -->", "").strip()
    pdf = FPDF()
    pdf.set_margins(10 if quick_mode else 18, 9 if quick_mode else 17, 10 if quick_mode else 18)
    pdf.set_auto_page_break(auto=True, margin=9 if quick_mode else 17)
    pdf.add_page()
    ttf_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    pdf.add_font("DejaVu", "", os.path.join(ttf_dir, "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", os.path.join(ttf_dir, "DejaVuSans-Bold.ttf"))
    pdf.set_title(title)
    pdf.set_author("YN-12")

    if not quick_mode:
        pdf.set_fill_color(34, 39, 78)
        pdf.rect(0, 0, pdf.w, 48, style="F")
        pdf.set_xy(18, 9)
        pdf.set_font("DejaVu", "B", 8)
        pdf.set_text_color(190, 181, 255)
        pdf.cell(0, 5, "YN-12  |  LEARNING STUDIO")
        pdf.set_xy(18, 19)
        pdf.set_font("DejaVu", "B", 19)
        pdf.set_text_color(255, 255, 255)
        pdf.multi_cell(pdf.w-36, 9, title)
        pdf.set_xy(18, 39)
        pdf.set_font("DejaVu", "", 8)
        pdf.set_text_color(222, 224, 241)
        pdf.cell(0, 4, "CONCEPTS  •  FORMULAE  •  EXAM PRACTICE")
        pdf.set_y(56)
    else:
        pdf.set_font("DejaVu", "B", 12)
        pdf.set_fill_color(34, 39, 78)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(0, 8, title[:90], fill=True, ln=1)
        pdf.ln(1)
    pdf.set_text_color(30, 30, 38)

    temp_imgs = []
    def inline_runs(text: str, base_size: float = 8.1 if quick_mode else 10.5):
        # Preserve **bold** and render $inline LaTeX$ as actual math images.
        tokens = re.split(r'(\*\*.*?\*\*|\$[^$]+\$)', text)
        for token in tokens:
            if not token:
                continue
            if token.startswith("**") and token.endswith("**"):
                pdf.set_font("DejaVu", "B", base_size)
                pdf.write(6.4, token[2:-2])
                pdf.set_font("DejaVu", "", base_size)
            elif token.startswith("$") and token.endswith("$") and not token.startswith("$$"):
                tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
                temp_imgs.append(tmp)
                if render_latex_png(token[1:-1], tmp):
                    with Image.open(tmp) as im:
                        px_w, px_h = im.size
                    h_mm = min(6.0, max(3.5, px_h / 220 * 25.4))
                    w_mm = min(65.0, h_mm * px_w / max(px_h, 1))
                    if pdf.get_x() + w_mm > pdf.w - pdf.r_margin:
                        pdf.ln(6.4)
                    pdf.image(tmp, x=pdf.get_x(), y=pdf.get_y() + 0.4, w=w_mm, h=h_mm)
                    pdf.set_xy(pdf.get_x() + w_mm + 0.8, pdf.get_y())
                else:
                    pdf.set_font("DejaVu", "", base_size)
                    pdf.write(6.4, token[1:-1])
            else:
                pdf.set_font("DejaVu", "", base_size)
                pdf.write(6.4, token)

    try:
        parts = re.split(r'(\$\$[\s\S]+?\$\$)', markdown_content)
        for part in parts:
            if not part:
                continue
            if part.startswith("$$") and part.endswith("$$"):
                tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
                temp_imgs.append(tmp)
                if render_latex_png(part[2:-2], tmp):
                    with Image.open(tmp) as im:
                        px_w, px_h = im.size
                    w_mm = min((px_w / 220.0) * 25.4, pdf.w - pdf.l_margin - pdf.r_margin)
                    h_mm = w_mm * px_h / max(px_w, 1)
                    if pdf.get_y() + h_mm + 5 > pdf.h - pdf.b_margin:
                        pdf.add_page()
                    y = pdf.get_y()
                    pdf.set_fill_color(232, 247, 246)
                    pdf.set_draw_color(188, 225, 221)
                    pdf.rect(pdf.l_margin, y, pdf.w-pdf.l_margin-pdf.r_margin, h_mm+8, style="DF")
                    pdf.image(tmp, x=(pdf.w - w_mm) / 2, y=y+4, w=w_mm)
                    pdf.set_y(y+h_mm+11)
                else:
                    pdf.set_font("DejaVu", "", 8.2 if quick_mode else 10.5)
                    pdf.multi_cell(0, 6.5, part[2:-2].strip())
                continue

            for raw_line in part.splitlines():
                line = raw_line.rstrip()
                stripped = line.strip()
                if not stripped:
                    pdf.ln(2.5)
                    continue
                if stripped in ("---", "***", "___"):
                    pdf.set_draw_color(205, 201, 216)
                    y = pdf.get_y() + 1
                    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
                    pdf.ln(4)
                    continue
                heading = re.match(r'^(#{1,3})\s+(.*)$', stripped)
                if heading:
                    level = len(heading.group(1))
                    pdf.ln(2 if level == 1 else 1)
                    pdf.set_fill_color(43, 49, 91) if level == 1 else pdf.set_fill_color(239, 237, 250)
                    pdf.set_text_color(255, 255, 255) if level == 1 else pdf.set_text_color(104, 78, 166)
                    pdf.set_font("DejaVu", "B", {1: 13, 2: 12, 3: 10.5}[level])
                    pdf.multi_cell(0, {1: 9, 2: 8, 3: 7}[level], heading.group(2), fill=(level <= 2))
                    pdf.set_text_color(30, 30, 38)
                    pdf.ln(1)
                    continue
                if stripped.startswith("> "):
                    pdf.set_x(pdf.l_margin + 4)
                    pdf.set_fill_color(255, 247, 226)
                    pdf.set_text_color(126, 83, 22)
                    pdf.set_font("DejaVu", "", 10)
                    pdf.multi_cell(0, 7, stripped[2:], fill=True)
                    pdf.ln(2)
                    pdf.set_text_color(30, 30, 38)
                    continue
                bullet = re.match(r'^(?:[-*+]|\d+[.)])\s+(.*)$', stripped)
                if bullet:
                    marker = "• " if stripped.startswith(("-", "*", "+")) else re.match(r'^\d+[.)]', stripped).group(0) + " "
                    pdf.set_x(pdf.l_margin + 3)
                    pdf.set_font("DejaVu", "", 10.5)
                    pdf.write(6.5, marker)
                    inline_runs(bullet.group(1))
                    pdf.ln(7)
                    continue
                pdf.set_x(pdf.l_margin)
                pdf.set_font("DejaVu", "", 10.5)
                inline_runs(stripped)
                pdf.ln(7)
        return bytes(pdf.output())
    finally:
        for path in temp_imgs:
            if os.path.exists(path):
                os.remove(path)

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


# Use the shared high-fidelity renderer for both Streamlit and website exports.
from pdf_renderer import build_pdf_bytes, render_latex_png, normalise_math_delimiters as _normalise_math_delimiters
