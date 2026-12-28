from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import secrets
import time
import io
import json
import logging
import mimetypes
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
import re
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import Response as RawResponse
from fastapi.staticfiles import StaticFiles
from api.agent import YN12Agent, build_pdf_bytes, build_docx_bytes
from api.comfyui import run_workflow
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from security import hash_password, verify_password
from yn12_core import load_vault_from_drive, save_vault_to_drive, send_signup_confirmation, send_login_notification, send_login_otp, export_google_doc

logger = logging.getLogger("yn12.auth")

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBSITE_DIR = os.path.join(APP_DIR, "website")
IS_PRODUCTION = os.getenv("YN12_ENV", "development").lower() == "production"
SESSION_SECRET = os.getenv("YN12_SESSION_SECRET", "")
if IS_PRODUCTION and len(SESSION_SECRET) < 32:
    raise RuntimeError("Set YN12_SESSION_SECRET to a random value of at least 32 characters.")
if not SESSION_SECRET:
    # Local-only fallback. Production refuses to start without a persistent secret.
    import secrets
    SESSION_SECRET = secrets.token_urlsafe(48)

app = FastAPI(title="YN-12 API", version="0.1.0")
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="yn12_session",
    max_age=60 * 60 * 24 * 14,
    same_site="lax",
    https_only=IS_PRODUCTION,
)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
MAX_CHAT_COUNT = 30
JOB_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="yn12-job")
JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()
LOGIN_OTP_CHALLENGES: dict[str, dict[str, Any]] = {}
LOGIN_OTP_REQUESTS: dict[str, list[float]] = {}
LOGIN_OTP_LOCK = threading.Lock()
LOGIN_OTP_PEPPER = secrets.token_bytes(32)


def _submit_job(owner: str, function, *args):
    job_id = uuid.uuid4().hex
    now = datetime.datetime.now(datetime.timezone.utc).timestamp()
    with JOBS_LOCK:
        for old_id, old_job in list(JOBS.items()):
            if old_job.get("status") in ("completed", "failed") and now - old_job.get("created", now) > 3600:
                JOBS.pop(old_id, None)
        active = sum(1 for item in JOBS.values() if item.get("status") in ("queued", "running"))
        if active >= 4:
            raise HTTPException(status_code=429, detail="YN-12 is already processing several tasks. Please wait and try again.")
        while len(JOBS) >= 100:
            removable = next((key for key, value in JOBS.items() if value.get("status") in ("completed", "failed")), None)
            if removable is None:
                break
            JOBS.pop(removable, None)
        JOBS[job_id] = {"owner": owner, "status": "queued", "result": None, "error": None, "created": now}
    def work():
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "running"
        try:
            result = function(*args)
            with JOBS_LOCK:
                JOBS[job_id]["result"] = result
                JOBS[job_id]["status"] = "completed"
        except Exception as error:
            with JOBS_LOCK:
                JOBS[job_id]["error"] = str(getattr(error, "detail", error))[:500]
                JOBS[job_id]["status"] = "failed"
    JOB_POOL.submit(work)
    return job_id




class SignupInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=256)


class LoginInput(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class VerifyLoginOtpInput(BaseModel):
    challenge_id: str = Field(min_length=32, max_length=64)
    code: str = Field(min_length=6, max_length=6, pattern="^[0-9]{6}$")


class SaveChatInput(BaseModel):
    messages: list[dict[str, Any]] = Field(min_length=1, max_length=100)
    slate_title: str = Field(default="Untitled Document", max_length=200)
    slate_content: str = Field(default="", max_length=200000)


class ChatInput(BaseModel):
    chat_id: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=20000)
    mode: str = Field(default="chat", max_length=30)
    attachments: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


class SlateInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(max_length=200000)


class ComfyUIInput(BaseModel):
    kind: str
    prompt: str = Field(min_length=1, max_length=4000)
    workflow: dict[str, Any]
    reference_image_b64: str | None = None


class WorkspaceInput(BaseModel):
    kind: str = Field(pattern="^(python|website)$")
    code: str = Field(max_length=200000)


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise HTTPException(status_code=503, detail=f"Server configuration is missing: {name}")
    return value


def load_root_vault() -> dict[str, Any]:
    url = os.getenv("APPS_SCRIPT_URL", "").strip()
    secret = os.getenv("DRIVE_SECRET", "").strip()
    started = time.perf_counter()
    try:
        vault = load_vault_from_drive(url, secret)
        logger.info("YN-12 timing: vault_load_ms=%.0f", (time.perf_counter() - started) * 1000)
        return vault
    except Exception as error:
        logger.exception("YN-12 vault load failed after %.0f ms", (time.perf_counter() - started) * 1000)
        raise HTTPException(status_code=503, detail="Could not load the YN-12 account vault.") from error


def save_root_vault(vault: dict[str, Any]) -> None:
    url = os.getenv("APPS_SCRIPT_URL", "").strip()
    secret = os.getenv("DRIVE_SECRET", "").strip()
    try:
        save_vault_to_drive(vault, url, secret)
    except Exception as error:
        raise HTTPException(status_code=503, detail="Could not save the YN-12 account vault.") from error


def _send_welcome_email(name: str, recipient: str) -> bool:
    sent, _message = send_signup_confirmation(name, recipient, dict(os.environ))
    return sent


def _send_login_email(name: str, recipient: str) -> bool:
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    sent, _message = send_login_notification(
        name, recipient, dict(os.environ), now.strftime("%A, %d %B %Y at %I:%M:%S %p IST")
    )
    return sent


def current_email(request: Request) -> str:
    email = request.session.get("email")
    if not email:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Please sign in.")
    return str(email)


def _user_vault(root: dict[str, Any], email: str) -> dict[str, Any]:
    user = root.get("users", {}).get(email)
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Your session is no longer valid. Please sign in again.")
    vault = user.setdefault("vault", {"memories": [], "chats": {}})
    vault.setdefault("memories", [])
    vault.setdefault("chats", {})
    return vault


@app.middleware("http")
async def same_origin_write_protection(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin:
            parsed_origin = urllib.parse.urlparse(origin)
            if parsed_origin.netloc.lower() != request.headers.get("host", "").lower():
                return Response("Cross-origin request blocked.", status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return Response("Cross-origin request blocked.", status_code=403)
    return await call_next(request)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "yn12-api"}


@app.get("/api/diagnostics")
def diagnostics(email: str = Depends(current_email)):
    vault_configured = bool(_env("APPS_SCRIPT_URL") and _env("DRIVE_SECRET"))
    chat_configured = bool(_env("CF_ACCOUNT_ID") and _env("CF_API_TOKEN"))
    chat_generation = {
        "configured": chat_configured,
        "provider": "Cloudflare Workers AI",
        "model": _env("CF_CHAT_MODEL", "@cf/google/gemma-4-26b-a4b-it"),
        "detail": "Configured" if chat_configured else "Add CF_ACCOUNT_ID and CF_API_TOKEN.",
    }
    return {
        "vault": {"configured": vault_configured},
        "chat_generation": chat_generation,
        "image_generation": {"configured": bool(_env("CF_ACCOUNT_ID") and _env("CF_API_TOKEN"))},
        "video_generation": {"configured": True, "provider": "Hugging Face Wan 2.2 ZeroGPU"},
        "comfyui": {"configured": bool(_env("COMFYUI_BASE_URL"))},
        "smtp": {"configured": bool(_env("SMTP_HOST") and _env("SMTP_USERNAME") and _env("SMTP_PASSWORD") and _env("SMTP_FROM_EMAIL"))},
    }


@app.post("/api/auth/signup")
def signup(data: SignupInput, request: Request):
    name = data.name.strip()
    email = data.email.strip().lower()
    if not name or not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=400, detail="Enter a valid name and email address.")
    root = load_root_vault()
    users = root.setdefault("users", {})
    if email in users:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    users[email] = {
        "name": name,
        "password": hash_password(data.password),
        "vault": {"memories": [], "chats": {}},
    }
    save_root_vault(root)
    request.session.clear()
    request.session["email"] = email
    request.session["name"] = name
    email_sent = _send_welcome_email(name, email)
    return {"ok": True, "email": email, "name": name, "welcome_email_sent": email_sent}


@app.post("/api/auth/login")
def login(data: LoginInput, request: Request):
    login_started = time.perf_counter()
    email = data.email.strip().lower()
    root = load_root_vault()
    user = root.get("users", {}).get(email)
    valid, upgrade = verify_password(data.password, user.get("password", "") if isinstance(user, dict) else "")
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if not all(_env(key) for key in ("APPS_SCRIPT_URL", "DRIVE_SECRET")):
        raise HTTPException(status_code=503, detail="Email OTP is not configured. Please contact the YN-12 administrator.")
    now = time.time()
    with LOGIN_OTP_LOCK:
        for old_id, old in list(LOGIN_OTP_CHALLENGES.items()):
            if old["expires"] < now or old.get("attempts", 0) >= 5:
                LOGIN_OTP_CHALLENGES.pop(old_id, None)
        requests = [stamp for stamp in LOGIN_OTP_REQUESTS.get(email, []) if now - stamp < 600]
        if len(requests) >= 3:
            raise HTTPException(status_code=429, detail="Too many login code requests. Please wait 10 minutes.")
        LOGIN_OTP_REQUESTS[email] = requests + [now]
    code = f"{secrets.randbelow(1000000):06d}"
    challenge_id = uuid.uuid4().hex
    otp_send_started = time.perf_counter()
    try:
        sent, detail = send_login_otp(user.get("name", email), email, dict(os.environ), code)
        logger.info("YN-12 timing: otp_email_send_ms=%.0f", (time.perf_counter() - otp_send_started) * 1000)
    except Exception as error:
        logger.exception("YN-12 login OTP setup failed (%s) after %.0f ms", type(error).__name__, (time.perf_counter() - otp_send_started) * 1000)
        raise HTTPException(status_code=503, detail="Could not send your login code. Check the email service settings and try again.") from error
    if not sent:
        # Keep the SMTP diagnostic in server logs only; never expose it to the browser.
        safe_detail = re.sub(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\\.[A-Z]{2,}", "[email]", str(detail), flags=re.IGNORECASE)
        logger.error("YN-12 login OTP delivery failed: %s", safe_detail[:300])
        raise HTTPException(status_code=503, detail="Could not send your login code. Check the email service settings and try again.")
    if upgrade:
        user["password"] = hash_password(data.password)
        save_root_vault(root)
    digest = hashlib.sha256(LOGIN_OTP_PEPPER + challenge_id.encode() + code.encode()).hexdigest()
    with LOGIN_OTP_LOCK:
        LOGIN_OTP_CHALLENGES[challenge_id] = {
            "email": email, "name": user.get("name", email), "digest": digest,
            "expires": now + 300, "attempts": 0,
        }
    request.session.clear()
    logger.info("YN-12 timing: login_total_ms=%.0f", (time.perf_counter() - login_started) * 1000)
    return {"ok": True, "otp_required": True, "challenge_id": challenge_id, "email_hint": email[:2] + "***" + email[email.find("@"):], "expires_in": 300}


@app.post("/api/auth/verify-otp")
def verify_login_otp(data: VerifyLoginOtpInput, request: Request):
    verify_started = time.perf_counter()
    now = time.time()
    with LOGIN_OTP_LOCK:
        challenge = LOGIN_OTP_CHALLENGES.get(data.challenge_id)
        if not challenge or challenge["expires"] < now:
            LOGIN_OTP_CHALLENGES.pop(data.challenge_id, None)
            raise HTTPException(status_code=400, detail="That code has expired. Please log in again to request a new one.")
        if challenge["attempts"] >= 5:
            LOGIN_OTP_CHALLENGES.pop(data.challenge_id, None)
            raise HTTPException(status_code=429, detail="Too many incorrect codes. Please log in again.")
        digest = hashlib.sha256(LOGIN_OTP_PEPPER + data.challenge_id.encode() + data.code.encode()).hexdigest()
        if not hmac.compare_digest(digest, challenge["digest"]):
            challenge["attempts"] += 1
            remaining = 5 - challenge["attempts"]
            if remaining <= 0:
                LOGIN_OTP_CHALLENGES.pop(data.challenge_id, None)
                raise HTTPException(status_code=429, detail="Too many incorrect codes. Please log in again.")
            raise HTTPException(status_code=400, detail=f"Incorrect code. {remaining} attempts remaining.")
        LOGIN_OTP_CHALLENGES.pop(data.challenge_id, None)
    request.session.clear()
    request.session["email"] = challenge["email"]
    request.session["name"] = challenge["name"]
    notification_started = time.perf_counter()
    login_email_sent = _send_login_email(challenge["name"], challenge["email"])
    logger.info("YN-12 timing: login_notification_ms=%.0f", (time.perf_counter() - notification_started) * 1000)
    logger.info("YN-12 timing: otp_verify_total_ms=%.0f", (time.perf_counter() - verify_started) * 1000)
    return {"ok": True, "email": challenge["email"], "name": challenge["name"], "login_email_sent": login_email_sent}


@app.post("/api/auth/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/api/me")
def me(request: Request, email: str = Depends(current_email)):
    root = load_root_vault()
    user = root.get("users", {}).get(email)
    if not isinstance(user, dict):
        request.session.clear()
        raise HTTPException(status_code=401, detail="Your session is no longer valid. Please sign in again.")
    return {"email": email, "name": user.get("name", email)}


@app.get("/api/vault")
def get_vault(email: str = Depends(current_email)):
    root = load_root_vault()
    vault = _user_vault(root, email)
    chats = vault.get("chats", {})
    def _updated_sort_key(item):
        value = item.get("updated_at", "")
        if value:
            try:
                return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                pass
        legacy = item.get("updated", "")
        try:
            parsed = datetime.datetime.strptime(legacy, "%b %d, %I:%M %p")
            parsed = parsed.replace(year=datetime.datetime.now().year)
            return parsed.timestamp()
        except (TypeError, ValueError):
            return 0

    summaries = [
        {
            "id": chat_id,
            "title": item.get("title", "Chat"),
            "updated": item.get("updated", ""),
            "updated_at": item.get("updated_at", ""),
        }
        for chat_id, item in chats.items()
    ]
    summaries.sort(key=_updated_sort_key, reverse=True)
    return {"memories": vault.get("memories", []), "chats": summaries[:MAX_CHAT_COUNT]}


@app.post("/api/memories")
def add_memory(data: dict[str, str], email: str = Depends(current_email)):
    fact = str(data.get("fact", "")).strip()
    if not fact or len(fact) > 2000:
        raise HTTPException(status_code=400, detail="Memory must contain 1–2000 characters.")
    root = load_root_vault()
    vault = _user_vault(root, email)
    if fact not in vault["memories"]:
        vault["memories"].append(fact)
        save_root_vault(root)
    return {"memories": vault["memories"]}


@app.delete("/api/memories")
def delete_memory(data: dict[str, str], email: str = Depends(current_email)):
    fact = str(data.get("fact", "")).strip()
    root = load_root_vault()
    vault = _user_vault(root, email)
    vault["memories"] = [item for item in vault["memories"] if item != fact]
    save_root_vault(root)
    return {"memories": vault["memories"]}


@app.post("/api/chats/{chat_id}")
def save_chat(chat_id: str, data: SaveChatInput, email: str = Depends(current_email)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", chat_id):
        raise HTTPException(status_code=400, detail="Invalid chat identifier.")
    cleaned = []
    for message in data.messages:
        role = message.get("role")
        if role not in ("user", "assistant"):
            raise HTTPException(status_code=400, detail="Chat messages must have user or assistant roles.")
        content = str(message.get("content", ""))
        if len(content) > 20000:
            raise HTTPException(status_code=413, detail="A chat message is too large.")
        images, videos = [], []
        for media, destination, max_bytes in (
            (message.get("images", []), images, 4 * 1024 * 1024),
            (message.get("videos", []), videos, 8 * 1024 * 1024),
        ):
            if not isinstance(media, list) or len(media) > 8:
                raise HTTPException(status_code=400, detail="Invalid chat attachment list.")
            for item in media:
                encoded = item.get("b64", "") if isinstance(item, dict) else ""
                try:
                    raw = base64.b64decode(encoded, validate=True)
                except Exception as error:
                    raise HTTPException(status_code=400, detail="A chat attachment is invalid.") from error
                if len(raw) > max_bytes:
                    raise HTTPException(status_code=413, detail="A chat attachment exceeds the storage limit.")
                destination.append({
                    "b64": encoded,
                    "caption": str(item.get("caption", ""))[:300],
                    "filename": str(item.get("filename", "attachment"))[:160],
                    "mime": str(item.get("mime", "image/jpeg" if destination is images else "video/mp4"))[:80],
                })
        cleaned.append({
            "role": role,
            "content": content,
            "tools": [str(tool)[:120] for tool in message.get("tools", [])[:20]],
            "images": images,
            "videos": videos,
        })

    first_user = next((m["content"] for m in cleaned if m["role"] == "user" and m["content"]), "Saved Chat")
    title = re.sub(r"\s+", " ", first_user).strip()[:42]
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    root = load_root_vault()
    vault = _user_vault(root, email)
    existing = vault["chats"].get(chat_id, {})
    vault["chats"][chat_id] = {
        "title": title,
        "updated": now.strftime("%b %d, %I:%M %p"),
        "updated_at": now.isoformat(),
        "messages": cleaned,
        "slate_title": data.slate_title,
        "slate_content": data.slate_content,
        "workspace_kind": existing.get("workspace_kind", ""),
        "workspace_code": existing.get("workspace_code", ""),
    }
    while len(vault["chats"]) > MAX_CHAT_COUNT:
        del vault["chats"][next(iter(vault["chats"]))]
    save_root_vault(root)
    return {"ok": True, "id": chat_id, "title": title}


@app.post("/api/chat/jobs", status_code=202)
def create_chat_job(data: ChatInput, email: str = Depends(current_email)):
    job_id = _submit_job(email, chat, data, email)
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, email: str = Depends(current_email)):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job or job.get("owner") != email:
            raise HTTPException(status_code=404, detail="Job not found.")
        result = {"job_id": job_id, "status": job["status"]}
        if job["status"] == "completed":
            result["result"] = job["result"]
        elif job["status"] == "failed":
            result["error"] = job["error"]
        return result


@app.post("/api/chat")
def chat(data: ChatInput, email: str = Depends(current_email)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", data.chat_id):
        raise HTTPException(status_code=400, detail="Invalid chat identifier.")
    if data.mode not in ("chat", "image", "video", "python", "website", "slate"):
        raise HTTPException(status_code=400, detail="Unsupported workspace mode.")
    if not data.prompt.strip():
        raise HTTPException(status_code=400, detail="Enter a message first.")
    if len(data.attachments) > 8:
        raise HTTPException(status_code=413, detail="You can attach up to 8 files per message.")

    root = load_root_vault()
    vault = _user_vault(root, email)
    saved = vault["chats"].get(data.chat_id, {})
    history = saved.get("messages", []) if isinstance(saved, dict) else []
    agent = YN12Agent(
        root=root,
        email=email,
        chat_id=data.chat_id,
        messages=history,
        slate_title=saved.get("slate_title", "Untitled Document"),
        slate_content=saved.get("slate_content", ""),
    )
    memories_before = list(agent.vault.get("memories", []))
    prompt = data.prompt.strip()
    if data.mode == "python":
        prompt = "You are in the YN-12 Python workspace. Write or explain Python code for the user's request. When code is requested, return one complete Python code block and a brief explanation. Do not claim to have executed it.\n\n" + prompt
    elif data.mode == "website":
        prompt = "You are in the YN-12 Website Builder. Create a complete responsive website for the user's request. Return one self-contained HTML code block with embedded CSS and JavaScript, then a brief note. Do not claim deployment.\n\n" + prompt
    elif data.mode == "slate":
        quick_sheet = bool(re.search(r"\b(one[- ]page|1[- ]page|quick revision|last[- ]minute revision|formula sheet|revision sheet)\b", prompt, re.I))
        long_notes = bool(re.search(r"\b(10\s*\+\s*pages?|detailed notes|comprehensive notes|full chapter notes|in[- ]depth notes)\b", prompt, re.I))
        if quick_sheet:
            slate_scope = (
                "OUTPUT TYPE: ONE-PAGE QUICK REVISION SHEET. Keep it to one printed A4 page. "
                "Start the Markdown document with the exact marker <!-- YN12_QUICK_REVISION --> so the PDF exporter uses its compact one-page layout. "
                "Use compact but readable content, dense two-column-style sections using short headings and tables. "
                "Include every high-priority in-syllabus formula with symbol meanings and SI units, key graphs/laws, "
                "common question archetypes, the first step or method for each archetype, high-frequency traps, and "
                "a tiny checklist. Prioritize completeness over prose; do not add long explanations or worked examples. "
                "Do not silently omit a formula: if the scope is too broad, clearly state the chapter/topic boundary."
            )
        elif long_notes:
            slate_scope = (
                "OUTPUT TYPE: COMPREHENSIVE DETAILED NOTES, AT LEAST 10 A4 PAGES when the requested scope supports it. "
                "Develop every syllabus subtopic in depth: intuition, definitions, laws, derivations, formula conditions, "
                "symbols and units, diagrams described clearly, solved conceptual and numerical examples, question types, "
                "common misconceptions, exam-style practice with worked answers, and end-of-section recap. "
                "Do not pad or repeat; page count must come from substantive coverage. If scope is only one small topic, "
                "explain that honestly rather than inventing material."
            )
        else:
            slate_scope = (
                "Choose a suitable depth for the request. If it asks for detailed notes, provide comprehensive coverage; "
                "if it asks for quick revision, produce a concise one-page sheet."
            )
        prompt = (
            "You are creating a publication-quality, exam-useful study document for YN-12 Slate. " + slate_scope + " "
            "Use a clear title, logical section hierarchy, **bold** key terms, Markdown lists and tables, and LaTeX "
            "for important equations (inline $...$, display $...$). Use labelled blockquotes: > **Important:**, "
            "> **Exam tip:**, > **Common mistake:**, > **Formula:**, > **Remember:** for colour-coded callouts. "
            "For PYQ and past-paper analysis, use search_web several times with targeted queries. Prioritize official "
            "CBSE/CBSE Academic/NCERT sources, retrieve and compare available sample papers, question papers, marking "
            "schemes and syllabus documents. Report years/sets only when verified; identify recurring concepts, "
            "question archetypes, mark patterns and changes across years. Add a source list with titles and direct URLs. "
            "Clearly label generated practice questions; never present invented questions as actual PYQs. "
            "For each numerical solution show givens, required quantity, formula, substitution, calculation and units. "
            "Call open_slate with the complete finished Markdown document. Do not merely provide an outline."
            "\\n\\n" + prompt
        )

    try:
        user_images = []
        for item in data.attachments:
            if str(item.get("mime", "")).startswith("image/"):
                raw = base64.b64decode(item.get("b64", ""), validate=True)
                if len(raw) > 8 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="An image exceeds the 8 MB upload limit.")
                user_images.append({"b64": item.get("b64", ""), "caption": str(item.get("name", "image"))[:160], "filename": str(item.get("name", "image.png"))[:160], "mime": str(item.get("mime", "image/png"))[:80]})
        if data.mode in ("image", "video"):
            agent._pending_user_images = user_images
            agent.images, agent.videos, agent.tools_used = [], [], []
            agent.messages = history + [{"role": "user", "content": prompt, "images": user_images}]
            reply = agent.generate_image(prompt) if data.mode == "image" else agent.generate_video(prompt)
            result = {"reply": reply, "tools": agent.tools_used, "images": agent.images, "videos": agent.videos,
                      "slate_title": agent.slate_title, "slate_content": agent.slate_content,
                      "messages": history + [
                          {"role": "user", "content": prompt, "images": user_images},
                          {"role": "assistant", "content": reply, "tools": agent.tools_used, "images": agent.images, "videos": agent.videos},
                      ]}
        else:
            result = agent.run(prompt, data.attachments)
    except HTTPException:
        raise
    except Exception as error:
        # Keep direct image/video requests usable when the optional Ollama endpoint is offline.
        if data.mode == "chat" and re.search(r"\b(video|animation|animate|mp4)\b", prompt, re.I):
            agent._pending_user_images = user_images
            agent.messages = history + [{"role": "user", "content": prompt, "images": user_images}]
            agent.images, agent.videos, agent.tools_used = [], [], []
            reply = agent.generate_video(prompt)
            result = {"reply": reply, "tools": agent.tools_used, "images": agent.images, "videos": agent.videos,
                      "slate_title": agent.slate_title, "slate_content": agent.slate_content,
                      "messages": history + [{"role": "user", "content": prompt, "images": user_images},
                          {"role": "assistant", "content": reply, "tools": agent.tools_used, "images": agent.images, "videos": agent.videos}]}
        elif data.mode == "chat" and re.search(r"\b(image|picture|photo|illustration|wallpaper|artwork)\b", prompt, re.I):
            agent._pending_user_images = user_images
            agent.messages = history + [{"role": "user", "content": prompt, "images": user_images}]
            agent.images, agent.videos, agent.tools_used = [], [], []
            reply = agent.generate_image(prompt)
            result = {"reply": reply, "tools": agent.tools_used, "images": agent.images, "videos": agent.videos,
                      "slate_title": agent.slate_title, "slate_content": agent.slate_content,
                      "messages": history + [{"role": "user", "content": prompt, "images": user_images},
                          {"role": "assistant", "content": reply, "tools": agent.tools_used, "images": agent.images, "videos": agent.videos}]}
        else:
            raise HTTPException(status_code=502, detail=f"YN-12 could not complete this request: {str(error)[:500]}") from error

    if data.mode == "slate":
        # Save the final Markdown answer when the model does not invoke open_slate.
        previous_slate = saved.get("slate_content", "") if isinstance(saved, dict) else ""
        if not agent.slate_content.strip() or agent.slate_content == previous_slate:
            document = str(result.get("reply", "")).strip()
            if document:
                agent.slate_content = document[:200000]
                if agent.slate_title == "Untitled Document":
                    heading = re.search(r"^#\\s+(.+)$", document, re.MULTILINE)
                    if heading:
                        agent.slate_title = heading.group(1).strip()[:200]
                result["slate_title"] = agent.slate_title
                result["slate_content"] = agent.slate_content

    messages = result.get("messages", [])
    if agent.vault.get("memories", []) != memories_before:
        latest_root = load_root_vault()
        latest_vault = _user_vault(latest_root, email)
        latest_vault["memories"] = agent.vault.get("memories", [])
        save_root_vault(latest_root)
    # The existing Streamlit vault stores video attachments only up to 8 MB.
    for message in messages:
        message["videos"] = [item for item in message.get("videos", []) if len(item.get("b64", "")) <= 11_184_812]
        message["images"] = [item for item in message.get("images", []) if len(item.get("b64", "")) <= 5_592_408]
    save_chat(data.chat_id, SaveChatInput(
        messages=messages[-100:],
        slate_title=result.get("slate_title", "Untitled Document"),
        slate_content=result.get("slate_content", ""),
    ), email)
    return {
        "reply": result.get("reply", ""),
        "tools": result.get("tools", []),
        "images": result.get("images", []),
        "videos": result.get("videos", []),
        "slate_title": result.get("slate_title", "Untitled Document"),
        "slate_content": result.get("slate_content", ""),
        "chat_id": data.chat_id,
    }


@app.get("/api/workspaces/{chat_id}")
def get_workspace(chat_id: str, email: str = Depends(current_email)):
    root = load_root_vault()
    chat = _user_vault(root, email)["chats"].get(chat_id, {})
    return {"kind": chat.get("workspace_kind", ""), "code": chat.get("workspace_code", "")}


@app.put("/api/workspaces/{chat_id}")
def save_workspace(chat_id: str, data: WorkspaceInput, email: str = Depends(current_email)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", chat_id):
        raise HTTPException(status_code=400, detail="Invalid chat identifier.")
    root = load_root_vault()
    vault = _user_vault(root, email)
    chat = vault["chats"].setdefault(chat_id, {
        "title": "Code workspace", "updated": "", "messages": [],
        "slate_title": "Untitled Document", "slate_content": "",
    })
    chat["workspace_kind"] = data.kind
    chat["workspace_code"] = data.code
    updated_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    chat["updated"] = updated_now.strftime("%b %d, %I:%M %p")
    chat["updated_at"] = updated_now.isoformat()
    save_root_vault(root)
    return {"ok": True}


@app.post("/api/comfyui/jobs", status_code=202)
def create_comfyui_job(data: ComfyUIInput, email: str = Depends(current_email)):
    job_id = _submit_job(email, comfyui_run, data, email)
    return {"job_id": job_id, "status": "queued"}


@app.post("/api/comfyui/run")
def comfyui_run(data: ComfyUIInput, email: str = Depends(current_email)):
    import base64
    reference = None
    if data.reference_image_b64:
        try:
            reference = base64.b64decode(data.reference_image_b64, validate=True)
        except Exception as error:
            raise HTTPException(status_code=400, detail="Reference image is invalid.") from error
        if len(reference) > 8 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Reference image exceeds 8 MB.")
        try:
            from PIL import Image
            image = Image.open(io.BytesIO(reference)).convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            reference = buffer.getvalue()
        except Exception as error:
            raise HTTPException(status_code=400, detail="Reference image could not be processed.") from error
    try:
        output, filename, category = run_workflow(data.kind, data.prompt, data.workflow, reference)
    except Exception as error:
        raise HTTPException(status_code=502, detail=f"ComfyUI workflow failed: {str(error)[:400]}") from error
    media_type = mimetypes.guess_type(filename)[0] or ("video/mp4" if category == "videos" else "image/gif" if category == "gifs" else "image/png")
    return {
        "filename": filename,
        "category": category,
        "media_type": media_type,
        "b64": base64.b64encode(output).decode(),
    }


@app.get("/api/slate/{chat_id}")
def get_slate(chat_id: str, email: str = Depends(current_email)):
    root = load_root_vault()
    vault = _user_vault(root, email)
    chat = vault["chats"].get(chat_id, {})
    return {"title": chat.get("slate_title", "Untitled Document"), "content": chat.get("slate_content", "")}


@app.put("/api/slate/{chat_id}")
def update_slate(chat_id: str, data: SlateInput, email: str = Depends(current_email)):
    root = load_root_vault()
    vault = _user_vault(root, email)
    chat = vault["chats"].get(chat_id)
    if not isinstance(chat, dict):
        chat = {"title": "Slate", "updated": "", "messages": []}
        vault["chats"][chat_id] = chat
    chat["slate_title"] = data.title
    chat["slate_content"] = data.content
    save_root_vault(root)
    return {"ok": True, "title": data.title}


@app.get("/api/slate/{chat_id}/pdf")
def export_slate_pdf(chat_id: str, email: str = Depends(current_email)):
    root = load_root_vault()
    chat = _user_vault(root, email)["chats"].get(chat_id)
    if not chat or not chat.get("slate_content", "").strip():
        raise HTTPException(status_code=404, detail="Slate is empty.")
    content = build_pdf_bytes(chat.get("slate_title", "YN-12 Slate"), chat["slate_content"])
    return RawResponse(content, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="yn12-slate.pdf"'})


@app.get("/api/slate/{chat_id}/docx")
def export_slate_docx(chat_id: str, email: str = Depends(current_email)):
    root = load_root_vault()
    chat = _user_vault(root, email)["chats"].get(chat_id)
    if not chat or not chat.get("slate_content", "").strip():
        raise HTTPException(status_code=404, detail="Slate is empty.")
    content = build_docx_bytes(chat.get("slate_title", "YN-12 Slate"), chat["slate_content"])
    return RawResponse(content, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                       headers={"Content-Disposition": 'attachment; filename="yn12-slate.docx"'})


@app.post("/api/slate/{chat_id}/google-docs")
def export_slate_google_docs(chat_id: str, email: str = Depends(current_email)):
    root = load_root_vault()
    chat = _user_vault(root, email)["chats"].get(chat_id)
    if not chat or not chat.get("slate_content", "").strip():
        raise HTTPException(status_code=404, detail="Slate is empty.")
    try:
        url = export_google_doc(
            chat.get("slate_title", "YN-12 Slate"),
            chat["slate_content"],
            _env("APPS_SCRIPT_URL"),
            _env("DRIVE_SECRET"),
        )
    except Exception as error:
        raise HTTPException(status_code=502, detail="Google Docs export failed.") from error
    return {"url": url}


@app.get("/api/chats/{chat_id}")
def get_chat(chat_id: str, email: str = Depends(current_email)):
    root = load_root_vault()
    vault = _user_vault(root, email)
    chat = vault["chats"].get(chat_id)
    if not isinstance(chat, dict):
        raise HTTPException(status_code=404, detail="Chat not found.")
    return chat


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: str, email: str = Depends(current_email)):
    root = load_root_vault()
    vault = _user_vault(root, email)
    if chat_id not in vault["chats"]:
        raise HTTPException(status_code=404, detail="Chat not found.")
    del vault["chats"][chat_id]
    save_root_vault(root)
    return {"ok": True}


# The website is served by this same origin so its HttpOnly session cookie is first-party.
if os.path.isdir(WEBSITE_DIR):
    app.mount("/", StaticFiles(directory=WEBSITE_DIR, html=True), name="website")
