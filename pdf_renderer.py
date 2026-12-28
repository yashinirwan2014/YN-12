"""Markdown and LaTeX PDF renderer shared by YN-12 interfaces."""
import os
import re
import tempfile

import markdown2
import matplotlib
matplotlib.use("Agg")
from matplotlib.mathtext import math_to_image
from matplotlib.font_manager import FontProperties
from PIL import Image, ImageDraw, ImageFont
from fpdf import FPDF


def normalise_math_delimiters(markdown: str) -> str:
    text = markdown
    text = re.sub(r"\\\[(.*?)\\\]", lambda m: "$$\n" + m.group(1).strip() + "\n$$", text, flags=re.S)
    text = re.sub(r"\\\((.*?)\\\)", lambda m: "$" + m.group(1).strip() + "$", text, flags=re.S)
    for env in ("equation*", "equation", "displaymath"):
        text = re.sub(
            rf"\\begin\{{{re.escape(env)}\}}(.*?)\\end\{{{re.escape(env)}\}}",
            lambda m: "$$\n" + m.group(1).strip() + "\n$$", text, flags=re.S,
        )
    return text


def _compatible(expr: str) -> str:
    value = expr.strip()
    for old, new in (
        (r"\dfrac", r"\frac"), (r"\tfrac", r"\frac"),
        (r"\operatorname", r"\mathrm"), (r"\boldsymbol", r"\mathbf"),
        (r"\overrightarrow", r"\vec"), (r"\implies", r"\Rightarrow"),
        (r"\iff", r"\Leftrightarrow"), (r"\ ", r"\,"),
    ):
        value = value.replace(old, new)
    return value


def _render_environment(expr: str, path: str, fontsize: int = 17) -> bool:
    match = re.search(
        r"\\begin\{(matrix|smallmatrix|array|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|cases|aligned|gathered|align\*?|gather\*?|multline\*?)\}(.*?)\\end\{\1\}",
        expr, flags=re.S,
    )
    if not match:
        return False
    env, body = match.group(1), match.group(2)
    if env == "array":
        body = re.sub(r"^\s*\{[lcr|]+\}", "", body)
        env = "matrix"
    elif env == "smallmatrix":
        env = "matrix"
    elif env in ("align", "align*", "gather", "gather*", "multline", "multline*"):
        env = "aligned" if env.startswith("align") else "gathered"
    rows = [row.strip() for row in re.split(r"\\\\", body) if row.strip()]
    if not rows:
        return False
    cells = [[cell.strip() for cell in row.split("&")] for row in rows]
    temp_paths = []
    try:
        rendered = []
        for row in cells:
            rendered_row = []
            for cell in row:
                tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
                temp_paths.append(tmp)
                math_to_image("$" + _compatible(cell or "0") + "$", tmp,
                              prop=FontProperties(size=fontsize), dpi=220)
                with Image.open(tmp) as im:
                    rendered_row.append(im.convert("RGBA").copy())
            rendered.append(rendered_row)
        ncols = max(len(row) for row in rendered)
        widths = [max((row[col].width for row in rendered if col < len(row)), default=1) for col in range(ncols)]
        heights = [max(im.height for im in row) for row in rendered]
        pad_x, pad_y, gap = 12, 7, 12
        grid_w = sum(widths) + gap * (ncols - 1)
        grid_h = sum(heights) + gap * (len(rendered) - 1)
        left, right = {
            "pmatrix": ("(", ")"), "bmatrix": ("[", "]"),
            "Bmatrix": ("{", "}"), "vmatrix": ("|", "|"),
            "Vmatrix": ("‖", "‖"), "cases": ("{", ""),
            "matrix": ("", ""), "aligned": ("", ""), "gathered": ("", ""),
        }[env]
        font_path = os.path.join(matplotlib.get_data_path(), "fonts", "ttf", "DejaVuSans.ttf")
        dfont = ImageFont.truetype(font_path, max(30, min(100, grid_h + 18)))
        probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        left_w = int(probe.textbbox((0, 0), left, font=dfont)[2]) + 8 if left else 0
        right_w = int(probe.textbbox((0, 0), right, font=dfont)[2]) + 8 if right else 0
        canvas = Image.new("RGBA", (grid_w + 2 * pad_x + left_w + right_w, grid_h + 2 * pad_y), (255, 255, 255, 0))
        draw = ImageDraw.Draw(canvas)
        y = pad_y
        for ri, row in enumerate(rendered):
            x = pad_x + left_w
            for ci, im in enumerate(row):
                canvas.alpha_composite(im, (x + (widths[ci] - im.width) // 2,
                                            y + (heights[ri] - im.height) // 2))
                x += widths[ci] + gap
            y += heights[ri] + gap
        if left:
            draw.text((2, max(0, (canvas.height - dfont.size) // 2 - 3)), left, font=dfont, fill=(20, 20, 28, 255))
        if right:
            draw.text((canvas.width - right_w, max(0, (canvas.height - dfont.size) // 2 - 3)), right, font=dfont, fill=(20, 20, 28, 255))
        canvas.save(path)
        return True
    finally:
        for tmp in temp_paths:
            if os.path.exists(tmp):
                os.remove(tmp)


def render_latex_png(expression: str, path: str) -> bool:
    try:
        if _render_environment(expression, path):
            return True
        math_to_image("$" + _compatible(expression) + "$", path,
                      prop=FontProperties(size=17), dpi=220, format="png")
        return True
    except Exception:
        return False


def _protect_math(text: str, image_paths: list[str]):
    text = normalise_math_delimiters(text)
    token_map = {}

    def make_image(expr: str, display: bool) -> str:
        path = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
        image_paths.append(path)
        if not render_latex_png(expr, path):
            return "[Math: " + expr.replace("\\", "") + "]"
        token = f"YN12MATHPLACEHOLDER{len(token_map):04d}END"
        token_map[token] = (path, display)
        return token

    text = re.sub(r"\$\$([\s\S]+?)\$\$", lambda m: make_image(m.group(1), True), text)
    text = re.sub(r"\$([^$\n]+?)\$", lambda m: make_image(m.group(1), False), text)
    return text, token_map


def _markdown_html(markdown_text: str) -> str:
    html = markdown2.markdown(
        markdown_text,
        extras=["tables", "fenced-code-blocks", "strike", "task_list", "cuddled-lists"],
    )
    html = re.sub(r'<input[^>]*type=["\']checkbox["\'][^>]*checked[^>]*>', "☑ ", html, flags=re.I)
    html = re.sub(r'<input[^>]*type=["\']checkbox["\'][^>]*>', "☐ ", html, flags=re.I)
    html = re.sub(r'<h([1-6])>', lambda m: f'<h{m.group(1)}><font color="#344078">', html, flags=re.I)
    html = re.sub(r'</h([1-6])>', lambda m: f'</font></h{m.group(1)}>', html, flags=re.I)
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
    image_paths = []
    try:
        protected, token_map = _protect_math(content, image_paths)
        html = _markdown_html(protected)
        for token, (path, display) in token_map.items():
            replacement = (
                f'<p align="center"><img src="{path}"/></p>'
                if display else f'<img src="{path}" height="18"/>'
            )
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
