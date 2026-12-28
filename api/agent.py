from __future__ import annotations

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
from gradio_client import Client, handle_file
from yn12_core import build_pdf_bytes, build_docx_bytes, prepare_uploaded_image, cloudflare_flux_image, wan22_image_to_video, export_google_doc, run_cloudflare_chat_tool_loop, current_time_ist, search_wikipedia_summary, search_web_results, save_memory_in_vault, search_chats_in_vault, safe_calculate_math as _safe_math



def _extract_document_content(name: str, mime: str, raw: bytes) -> str:
    """Extract searchable text and structural metadata from supported study files."""
    suffix = os.path.splitext(name.lower())[1]
    sections = [f"FILE: {name} | SIZE: {len(raw):,} bytes"]
    if suffix == ".pdf" or mime == "application/pdf":
        reader = PdfReader(io.BytesIO(raw))
        sections.append(f"PDF PAGE COUNT: {len(reader.pages)}")
        for page_no, page in enumerate(reader.pages, 1):
            try:
                page_text = page.extract_text(extraction_mode="layout") or page.extract_text() or ""
            except Exception as exc:
                page_text = f"[EXTRACTION ERROR: {str(exc)[:160]}]"
            sections.append(f"--- PAGE {page_no} ---\\n{page_text}")
        if not any(len(x) > 30 for x in sections[2:]):
            sections.append("WARNING: scanned/image-only PDF; OCR is required.")
    elif suffix == ".docx":
        from docx import Document
        doc = Document(io.BytesIO(raw))
        sections.append(f"DOCX PARAGRAPHS: {len(doc.paragraphs)} | TABLES: {len(doc.tables)}")
        sections.extend(p.text for p in doc.paragraphs if p.text.strip())
        for i, table in enumerate(doc.tables, 1):
            sections.append(f"--- TABLE {i} ---")
            sections.extend(" | ".join(cell.text.replace("\\n", " ") for cell in row.cells) for row in table.rows)
    elif suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        for ws in wb.worksheets:
            sections.append(f"--- SHEET: {ws.title} | DIMENSIONS: {ws.max_row} rows x {ws.max_column} columns ---")
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v) for v in row]
                if any(vals):
                    sections.append(" | ".join(vals))
        wb.close()
    elif suffix == ".pptx":
        from pptx import Presentation
        deck = Presentation(io.BytesIO(raw))
        sections.append(f"POWERPOINT SLIDE COUNT: {len(deck.slides)}")
        for i, slide in enumerate(deck.slides, 1):
            vals = [shape.text for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text.strip()]
            sections.append(f"--- SLIDE {i} ---\\n" + "\\n".join(vals))
    elif suffix in (".csv", ".tsv"):
        import csv
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig", errors="replace")), dialect=csv.excel_tab if suffix == ".tsv" else csv.excel))
        sections.append(f"DATASET ROWS: {max(0, len(rows)-1)} | COLUMNS: {len(rows[0]) if rows else 0}")
        if rows:
            sections.append("HEADERS: " + " | ".join(rows[0]))
            sections.extend(" | ".join(row) for row in rows[1:])
    elif suffix in (".txt", ".md", ".py", ".json", ".html", ".css", ".js", ".xml", ".yaml", ".yml", ".log") or mime.startswith("text/"):
        sections.append(raw.decode("utf-8-sig", errors="replace"))
    else:
        raise ValueError(f"Unsupported analysis format: {suffix or mime}")
    extracted = "\\n".join(sections)
    cap = 2_000_000
    if len(extracted) > cap:
        extracted = extracted[:cap] + f"\\n[EXTRACTION CAP: {cap:,} characters; source contained {len(extracted):,}. Remaining content was not extracted in this pass.]"
    return extracted


def _retrieve_document_chunks(text: str, query: str, limit: int = 36) -> tuple[str, dict]:
    """Split long documents into overlapping chunks and retrieve query-relevant passages."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9_+-]{2,}", query.lower())
    stop = {"the", "and", "for", "with", "from", "that", "this", "which", "what", "when", "where", "how", "into", "about", "make", "create", "please", "analyse", "analyze", "document", "study", "guide"}
    terms = list(dict.fromkeys(w for w in words if w not in stop))[:60]
    chunk_size, overlap = 2600, 350
    chunks = []
    start = 0
    while start < len(text):
        end = min(len(text), start + chunk_size)
        piece = text[start:end]
        if piece.strip():
            lower = piece.lower()
            score = sum(lower.count(term) * (2 if len(term) > 6 else 1) for term in terms)
            if start < 3500:
                score += 3
            chunks.append((score, start, end, piece))
        if end >= len(text):
            break
        start = end - overlap
    chunks.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    chosen = sorted(chunks[:limit], key=lambda item: item[1])
    retrieved = "\\n\\n".join(
        f"[RETRIEVED EXTRACT | characters {start:,}-{end:,} | relevance {score}]\\n{piece}"
        for score, start, end, piece in chosen
    )
    manifest = {
        "characters_extracted": len(text),
        "chunks_created": len(chunks),
        "chunks_retrieved": len(chosen),
        "coverage_percent_approx": round(min(100, sum(end-start for _, start, end, _ in chosen) / max(1, len(text)) * 100), 1),
    }
    return retrieved, manifest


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
        self.tools_used.append("🕒 Time")
        return current_time_ist()

    def calculate_math(self, expression: str) -> str:
        self.tools_used.append("🧮 Math")
        return safe_calculate_math(expression)

    def search_wikipedia(self, topic: str) -> str:
        self.tools_used.append(f"📚 Wikipedia ({topic})")
        return search_wikipedia_summary(topic)

    def search_web(self, query: str, max_results: int = 30, fetch_pages: int = 12) -> str:
        """Search the web with adjustable breadth; inspect up to 15 HTML/PDF source pages. Use 20–40 results for broad research and targeted queries for separate subtopics."""
        self.tools_used.append(f"🌐 Web ({query}; up to {max_results} results)")
        return search_web_results(query, max_results=max_results, fetch_pages=fetch_pages)

    def open_slate(self, title: str, markdown_content: str) -> str:
        """Opens or updates the YN-12 Slate document workspace with Markdown and LaTeX."""
        self.tools_used.append(f"📋 YN-12 Slate ({title})")
        self.slate_title = title[:200]
        self.slate_content = markdown_content[:200000]
        return f"Opened '{self.slate_title}' inside YN-12 Slate. The document is ready to edit and export."

    def export_slate_to_google_docs(self) -> str:
        """Export Slate through the shared original YN-12 Google Docs service."""
        self.tools_used.append("📘 Google Docs Export")
        if not self.slate_content.strip():
            return "YN-12 Slate is empty. Create a document first."
        try:
            url = export_google_doc(
                self.slate_title, self.slate_content,
                _env("APPS_SCRIPT_URL"), _env("DRIVE_SECRET")
            )
            return f"Created live Google Doc: {url}"
        except Exception as error:
            return f"Google Docs export failed: {error}"

    def _cloudflare_image(self, prompt: str) -> bytes:
        return cloudflare_flux_image(
            prompt, _env("CF_ACCOUNT_ID"), _env("CF_API_TOKEN")
        )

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
        return wan22_image_to_video(
            image_bytes, prompt,
            _env("HF_VIDEO_SPACE", "zerogpu-aoti/wan2-2-fp8da-aoti-faster"),
            _env("HF_TOKEN"),
        )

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
        self.tools_used.append("🧠 Saved Memory")
        return save_memory_in_vault(self.vault, fact)

    def search_past_chats(self, keyword: str = "") -> str:
        self.tools_used.append(f"🔎 Past Chats ({keyword or 'recent'})")
        return search_chats_in_vault(self.vault, self.chat_id, keyword)

    def ask(self, prompt: str, attachments: list[dict]) -> dict:
        memories = self.vault.get("memories", [])
        recent = [f"- {chat.get('title','Chat')} ({chat.get('updated','')})" for chat in list(self.vault.get("chats", {}).values())[-8:]]
        system = (
            "You are YN-12, a capable multimodal assistant and rigorous research/document-production system. "
            "For research, do not stop at one search. Break broad requests into targeted sub-queries, search multiple "
            "times, inspect source-page text where available, compare primary and secondary sources, and include source "
            "titles, dates and direct URLs. For CBSE academic work, prioritize the current official syllabus, NCERT "
            "textbooks/exemplar, CBSE sample papers, official question papers and marking schemes. Search by subject, "
            "chapter, year, paper set and document type. Build a source ledger and state which years/sets were actually "
            "found. Classify questions by chapter, subtopic, marks, cognitive skill, numerical/conceptual/derivation/"
            "case-based/ assertion-reason type and recurring pattern. Do not claim frequency without a defined set of "
            "papers. Separate verified verbatim PYQs from paraphrases and newly generated practice. Never invent years, "
            "sets, marks, citations, answer keys or syllabus claims. Flag inaccessible PDFs and evidence gaps. "
            "For detailed study documents, cover the full requested syllabus scope with explanations, derivations, "
            "formula conditions, symbol definitions, SI units, worked examples, conceptual checks, question archetypes, "
            "common errors and revision summaries. For quick sheets, prioritize completeness and concise tables. "
            "Use open_slate to save the complete document, not an outline, and preserve LaTeX and labelled callouts. "
            "Use tools when useful.\n"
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
                history_item = {"role": role, "content": item["content"]}
                if role == "user" and item.get("images"):
                    history_item["images"] = item["images"]
                history.append(history_item)
        user_content = prompt
        study_request = bool(re.search(
            r"\b(notes|study guide|revision sheet|formula sheet|question bank|pyq|previous[- ]year|past paper|chapter notes)\b",
            prompt.lower(),
        ))
        if study_request:
            study_sources = search_web_results(
                f"CBSE Class 12 {prompt} official NCERT CBSE question papers marking schemes",
                max_results=12,
                fetch_pages=5,
            )
            user_content += (
                "\n\n[RESEARCH SOURCES FOR THIS STUDY DOCUMENT]\n"
                + study_sources
                + "\n\nUse only identifiable, verifiable PYQs from these sources. "
                  "Never invent a year, set, question wording, marks or answer key. "
                  "If the search does not verify actual PYQs, state that clearly and label any "
                  "newly written questions as practice—not PYQs. Include source URLs and paper years. "
                  "Organise notes with clear headings, properly formatted Markdown tables, "
                  "definitions, formulae with symbol meanings and units, worked examples, "
                  "common mistakes, and an exam-style question section. "
                  "For the current CBSE Class 12 2026–27 session, use 2027 as the board-exam target; verify the current official syllabus rather than reusing an old year. "
                  "Do not leave raw LaTeX delimiters, Markdown markers or explanatory bracket clutter."
            )
        images = []
        for item in attachments:
            name = str(item.get("name", "attachment"))[:160]
            mime = str(item.get("mime", "application/octet-stream"))
            raw = base64.b64decode(item.get("b64", ""), validate=True)
            if len(raw) > 20 * 1024 * 1024: raise ValueError(f"{name} exceeds the 20 MB per-file upload limit.")
            if mime.startswith("image/"):
                image = Image.open(io.BytesIO(raw))
                if image.width * image.height > 25_000_000:
                    raise ValueError(f"{name} is too large to process safely.")
                original_bytes, scan_bytes = prepare_uploaded_image(raw)
                images.append(base64.b64encode(scan_bytes).decode())
                self._pending_user_images.append({
                    "b64": base64.b64encode(original_bytes).decode(),
                    "caption": name,
                    "filename": name,
                    "mime": "image/png",
                })
            elif mime == "application/pdf" or name.lower().endswith((".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".csv", ".tsv", ".txt", ".md", ".py", ".json", ".html", ".css", ".js", ".xml", ".yaml", ".yml", ".log")):
                try:
                    extracted = _extract_document_content(name, mime, raw)
                    retrieved, manifest = _retrieve_document_chunks(extracted, prompt, limit=36)
                    user_content += (
                        f"\\n\\n[DOCUMENT INDEX | {name}]\\n"
                        f"Extracted characters: {manifest['characters_extracted']:,}; "
                        f"chunks created: {manifest['chunks_created']}; "
                        f"chunks retrieved: {manifest['chunks_retrieved']}; "
                        f"approximate text coverage in this pass: {manifest['coverage_percent_approx']}%. "
                        "This is relevance-ranked retrieval, not a claim that every page was semantically reviewed. "
                        "Ask for targeted follow-up passes when complete page coverage is required.\\n"
                        f"[RETRIEVED SOURCE PASSAGES BEGIN]\\n{retrieved}\\n[RETRIEVED SOURCE PASSAGES END]"
                    )
                except Exception as error:
                    user_content += f"\\n\\n[Could not extract '{name}': {str(error)[:250]}]"
            else:
                user_content += f"\\n\\n[Attached file: {name}; unsupported for text extraction]"
        user_message = {"role": "user", "content": user_content}
        if images: user_message["images"] = images
        history.append(user_message)
        model = _env("CF_CHAT_MODEL", "@cf/google/gemma-4-26b-a4b-it")

        def execute_tool(name, args):
            target = self.tool_map.get(name)
            return target(**args) if target else f"Tool not found: {name}"

        history, message = run_cloudflare_chat_tool_loop(
            history, _env("CF_ACCOUNT_ID"), _env("CF_API_TOKEN"),
            self.tools, execute_tool, model=model, max_calls=4
        )
        reply = message.get("content", "")
        self.messages.append({"role": "user", "content": prompt, "images": self._pending_user_images})
        self.messages.append({"role": "assistant", "content": reply, "tools": self.tools_used, "images": self.images, "videos": self.videos})
        return {"reply": reply, "tools": self.tools_used, "images": self.images, "videos": self.videos, "slate_title": self.slate_title, "slate_content": self.slate_content, "messages": self.messages}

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
