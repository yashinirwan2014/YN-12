"""Markdown and LaTeX PDF renderer shared by YN-12 interfaces.

Uses a real Markdown-to-HTML parser and FPDF2's HTML layout engine so headings,
lists, tables, emphasis and paragraphs flow instead of being drawn line by line.
"""
import os
import re
import tempfile

import markdown2
import matplotlib
matplotlib.use("Agg")
from matplotlib.mathtext import math_to_image
from matplotlib.font_manager import FontProperties
from fpdf import FPDF


def normalise_math_delimiters(markdown: str) -> str:
    text = markdown
    text = re.sub(r"\\\\\\[(.*?)\\\\\\]", lambda m: "$$\n" + m.group(1).strip() + "\n$$", text, flags=re.S)
    text = re.sub(r"\\\\\\((.*?)\\\\\\)", lambda m: "$" + m.group(1).strip() + "$", text, flags=re.S)
    for env in ("equation*", "equation", "displaymath"):
        text = re.sub(
            rf"\\\\begin\\{{{re.escape(env)}\\}}(.*?)\\\\end\\{{{re.escape(env)}\\}}",
            lambda m: "$$\n" + m.group(1).strip() + "\n$$", text, flags=re.S,
        )
    return text


def _compatible(expr: str) -> str:
    value = expr.strip()
    for old, new in (
        (r"\\dfrac", r"\\frac"), (r"\\tfrac", r"\\frac"),
        (r"\\operatorname", r"\\mathrm"), (r"\\boldsymbol", r"\\mathbf"),
        (r"\\overrightarrow", r"\\vec"), (r"\\implies", r"\\Rightarrow"),
        (r"\\iff", r"\\Leftrightarrow"), (r"\\ ", r"\\,"),
    ):
        value = value.replace(old, new)
    return value


def render_latex_png(expression: str, path: str) -> bool:
    try:
        math_to_image("$" + _compatible(expression) + "$", path,
                      prop=FontProperties(size=17), dpi=220, format="png")
        return True
    except Exception:
        return False


def _protect_math(text: str, image_paths: list[str]) -> str:
    """Replace math with image tokens before Markdown parsing."""
    text = normalise_math_delimiters(text)
    token_map = {}

    def make_image(expr: str, display: bool) -> str:
        path = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
        image_paths.append(path)
        if not render_latex_png(expr, path):
            # Keep failed expressions readable rather than silently dropping them.
            return "[Math: " + expr.replace("\\", "") + "]"
        token = f"YN12MATHPLACEHOLDER{len(token_map):04d}END"
        token_map[token] = (path, display)
        return token

    text = re.sub(r"\\$\\$([\\s\\S]+?)\\$\\$", lambda m: make_image(m.group(1), True), text)
    text = re.sub(r"\\$([^$\n]+?)\\$", lambda m: make_image(m.group(1), False), text)
    return text, token_map


def _markdown_html(markdown_text: str) -> str:
    html = markdown2.markdown(
        markdown_text,
        extras=["tables", "fenced-code-blocks", "strike", "task_list", "cuddled-lists"],
    )
    # FPDF2's HTML parser supports the core tags, not browser form controls.
    html = re.sub(r'<input[^>]*type=["\']checkbox["\'][^>]*checked[^>]*>', "☑ ", html, flags=re.I)
    html = re.sub(r'<input[^>]*type=["\']checkbox["\'][^>]*>', "☐ ", html, flags=re.I)
    html = re.sub(r'<h([1-6])>', lambda m: f'<h{m.group(1)}><font color="#344078">', html, flags=re.I)
    html = re.sub(r'</h([1-6])>', "</font></h\\1>", html, flags=re.I)
    html = re.sub(r"<blockquote>", '<table border="0" cellpadding="5" bgcolor="#FFF7E2" width="100%"><tr><td>', html, flags=re.I)
    html = re.sub(r"</blockquote>", "</td></tr></table>", html, flags=re.I)
    html = re.sub(r"<code>", '<font face="Courier">', html, flags=re.I)
    html = re.sub(r"</code>", "</font>", html, flags=re.I)
    html = re.sub(r"<pre><code[^>]*>", '<table border="0" cellpadding="5" bgcolor="#F1F3F8" width="100%"><tr><td><font face="Courier">', html, flags=re.I)
    html = re.sub(r"</code></pre>", "</font></td></tr></table>", html, flags=re.I)
    html = re.sub(r"<table>", '<table border="1" cellpadding="4" cellspacing="0" width="100%">', html, flags=re.I)
    html = re.sub(r"<th>", '<th bgcolor="#EAEAF5">', html, flags=re.I)
    return html


def build_pdf_bytes(title: str, markdown_content: str) -> bytes:
    quick = "<!-- YN12_QUICK_REVISION -->" in markdown_content
    content = markdown_content.replace("<!-- YN12_QUICK_REVISION -->", "").strip()
    image_paths: list[str] = []
    try:
        protected, token_map = _protect_math(content, image_paths)
        html = _markdown_html(protected)
        for token, (path, display) in token_map.items():
            if display:
                replacement = f'<br/><p align="center"><img src="{path}" width="150"/></p><br/>'
            else:
                replacement = f'<img src="{path}" height="18"/>'
            html = html.replace(token, replacement)

        pdf = FPDF()
        pdf.set_margins(12 if quick else 17, 12 if quick else 16, 12 if quick else 17)
        pdf.set_auto_page_break(auto=True, margin=12 if quick else 16)
        pdf.add_page()
        pdf.set_title(title)
        pdf.set_author("YN-12")
        font_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
        pdf.add_font("DejaVu", "", os.path.join(font_dir, "DejaVuSans.ttf"))
        pdf.add_font("DejaVu", "B", os.path.join(font_dir, "DejaVuSans-Bold.ttf"))
        pdf.add_font("DejaVu", "I", os.path.join(font_dir, "DejaVuSans.ttf"))
        pdf.add_font("DejaVu", "BI", os.path.join(font_dir, "DejaVuSans-Bold.ttf"))
        pdf.set_font("DejaVu", size=8.8 if quick else 10)
        if not quick:
            pdf.set_fill_color(34, 39, 78)
            pdf.rect(0, 0, pdf.w, 43, style="F")
            pdf.set_xy(17, 8)
            pdf.set_font("DejaVu", "B", 8)
            pdf.set_text_color(190, 181, 255)
            pdf.cell(0, 5, "YN-12  |  LEARNING STUDIO")
            pdf.set_xy(17, 17)
            pdf.set_font("DejaVu", "B", 17)
            pdf.set_text_color(255, 255, 255)
            pdf.multi_cell(pdf.w - 34, 8, title)
            pdf.set_xy(17, 35)
            pdf.set_font("DejaVu", "", 7.5)
            pdf.set_text_color(222, 224, 241)
            pdf.cell(0, 4, "CONCEPTS  •  FORMULAE  •  EXAM PRACTICE")
            pdf.set_y(51)
        else:
            pdf.set_fill_color(34, 39, 78)
            pdf.set_text_color(255, 255, 255)
            pdf.set_font("DejaVu", "B", 12)
            pdf.multi_cell(0, 8, title, fill=True)
            pdf.ln(2)
        pdf.set_text_color(30, 30, 38)
        pdf.set_font("DejaVu", size=8.8 if quick else 10)
        pdf.write_html(html)
        return bytes(pdf.output())
    finally:
        for path in image_paths:
            if os.path.exists(path):
                os.remove(path)
