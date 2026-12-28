"""Unicode-safe Markdown and LaTeX PDF renderer shared by YN-12 interfaces."""
import os
import re
import tempfile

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
        widths = [max((row[c].width for row in rendered if c < len(row)), default=1) for c in range(ncols)]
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
    expr = _compatible(expression)
    try:
        if _render_environment(expr, path):
            return True
        math_to_image("$" + expr + "$", path, prop=FontProperties(size=16), dpi=240, format="png")
        return True
    except Exception:
        return False


def build_pdf_bytes(title: str, markdown_content: str) -> bytes:
    quick = "<!-- YN12_QUICK_REVISION -->" in markdown_content
    content = normalise_math_delimiters(markdown_content.replace("<!-- YN12_QUICK_REVISION -->", "").strip())
    pdf = FPDF()
    pdf.set_margins(10 if quick else 18, 9 if quick else 17, 10 if quick else 18)
    pdf.set_auto_page_break(auto=True, margin=9 if quick else 17)
    pdf.add_page()
    font_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    pdf.add_font("DejaVu", "", os.path.join(font_dir, "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", os.path.join(font_dir, "DejaVuSans-Bold.ttf"))
    pdf.set_title(title)
    pdf.set_author("YN-12")
    if not quick:
        pdf.set_fill_color(34, 39, 78)
        pdf.rect(0, 0, pdf.w, 48, style="F")
        pdf.set_xy(18, 9)
        pdf.set_font("DejaVu", "B", 8)
        pdf.set_text_color(190, 181, 255)
        pdf.cell(0, 5, "YN-12  |  LEARNING STUDIO")
        pdf.set_xy(18, 19)
        pdf.set_font("DejaVu", "B", 19)
        pdf.set_text_color(255, 255, 255)
        pdf.multi_cell(pdf.w - 36, 9, title)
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
    temp_images = []

    def math_image(expr: str, display: bool):
        path = tempfile.NamedTemporaryFile(suffix=".png", delete=False).name
        temp_images.append(path)
        if not render_latex_png(expr, path):
            pdf.set_font("DejaVu", "", 8.2 if quick else 10.5)
            fallback = expr.replace(chr(92), "")
            pdf.multi_cell(0, 6.5, fallback) if display else pdf.write(6.4, fallback)
            return
        with Image.open(path) as im:
            width_px, height_px = im.size
        if display:
            max_width = pdf.w - pdf.l_margin - pdf.r_margin
            width_mm = min(width_px / 240 * 25.4, max_width)
            height_mm = width_mm * height_px / max(width_px, 1)
            if pdf.get_y() + height_mm + 5 > pdf.h - pdf.b_margin:
                pdf.add_page()
            y = pdf.get_y()
            pdf.set_fill_color(232, 247, 246)
            pdf.set_draw_color(188, 225, 221)
            pdf.rect(pdf.l_margin, y, max_width, height_mm + 8, style="DF")
            pdf.image(path, x=(pdf.w - width_mm) / 2, y=y + 4, w=width_mm)
            pdf.set_y(y + height_mm + 11)
        else:
            height_mm = min(7.0, max(3.8, height_px / 240 * 25.4))
            width_mm = min(72.0, height_mm * width_px / max(height_px, 1))
            if pdf.get_x() + width_mm > pdf.w - pdf.r_margin:
                pdf.ln(6.5)
            pdf.image(path, x=pdf.get_x(), y=pdf.get_y() + 0.2, w=width_mm, h=height_mm)
            pdf.set_xy(pdf.get_x() + width_mm + 0.8, pdf.get_y())

    def inline(line: str, size: float = 8.1 if quick else 10.5):
        for token in re.split(r"(\*\*.*?\*\*|\$[^$]+\$)", line):
            if not token:
                continue
            if token.startswith("**") and token.endswith("**"):
                pdf.set_font("DejaVu", "B", size)
                pdf.write(6.4, token[2:-2])
            elif token.startswith("$") and token.endswith("$"):
                math_image(token[1:-1], False)
            else:
                pdf.set_font("DejaVu", "", size)
                pdf.write(6.4, token)

    try:
        for part in re.split(r"(\$\$[\s\S]+?\$\$)", content):
            if not part:
                continue
            if part.startswith("$$") and part.endswith("$$"):
                math_image(part[2:-2].strip(), True)
                continue
            for raw in part.splitlines():
                line = raw.rstrip()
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
                heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
                if heading:
                    level = len(heading.group(1))
                    size = {1: 13, 2: 12, 3: 10.5}[level]
                    pdf.ln(2 if level == 1 else 1)
                    pdf.set_fill_color(43, 49, 91) if level == 1 else pdf.set_fill_color(239, 237, 250)
                    pdf.set_text_color(255, 255, 255) if level == 1 else pdf.set_text_color(104, 78, 166)
                    pdf.set_font("DejaVu", "B", size)
                    inline(heading.group(2), size)
                    pdf.ln({1: 9, 2: 8, 3: 7}[level] - 6.4)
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
                bullet = re.match(r"^(?:[-*+]|\d+[.)])\s+(.*)$", stripped)
                if bullet:
                    marker = "• " if stripped.startswith(("-", "*", "+")) else re.match(r"^\d+[.)]", stripped).group(0) + " "
                    pdf.set_x(pdf.l_margin + 3)
                    pdf.set_font("DejaVu", "", 10.5)
                    pdf.write(6.5, marker)
                    inline(bullet.group(1))
                    pdf.ln(7)
                    continue
                pdf.set_x(pdf.l_margin)
                inline(stripped)
                pdf.ln(7)
        return bytes(pdf.output())
    finally:
        for path in temp_images:
            if os.path.exists(path):
                os.remove(path)
