import os
import tempfile
import unittest

from pdf_renderer import _markdown_html, normalise_math_delimiters, render_latex_png, build_pdf_bytes


class PDFRendererTests(unittest.TestCase):
    def test_markdown_headings_emphasis_lists_and_tables_are_converted(self):
        source = (
            "# Main heading\n\n"
            "#### Deep heading\n\n"
            "**Important term** and *emphasis*.\n\n"
            "- First item\n- Second item\n\n"
            "| Quantity | Unit |\n|---|---|\n| Current | A |\n"
        )
        html = _markdown_html(source)
        self.assertIn("<h1>", html)
        self.assertIn("<h4>", html)
        self.assertIn("<strong>Important term</strong>", html)
        self.assertIn("<table", html)
        self.assertNotIn("#### Deep heading", html)
        self.assertNotIn("**Important term**", html)

    def test_math_delimiters_are_normalised(self):
        source = r"Inline \(V=IR\) and display \[E=mc^2\]"
        result = normalise_math_delimiters(source)
        self.assertIn("$V=IR$", result)
        self.assertIn("$$", result)

    def test_fraction_and_matrix_math_render(self):
        with tempfile.TemporaryDirectory() as directory:
            fraction = os.path.join(directory, "fraction.png")
            matrix = os.path.join(directory, "matrix.png")
            self.assertTrue(render_latex_png(r"\frac{1}{2}+\alpha", fraction))
            self.assertTrue(render_latex_png(
                r"\begin{bmatrix}1&2\\3&4\end{bmatrix}", matrix
            ))
            self.assertGreater(os.path.getsize(fraction), 100)
            self.assertGreater(os.path.getsize(matrix), 100)

    def test_pdf_contains_multiple_pages_for_long_formatted_content(self):
        content = "# Study guide\n\n" + (
            "## Concept explanation\n\n"
            "**Key idea:** This is a properly formatted paragraph with a formula "
            r"$V=IR$ and a detailed explanation of the relationship between "
            "potential difference, current and resistance.\n\n"
            "| Symbol | Meaning | Unit |\n|---|---|---|\n"
            "| V | Potential difference | volt |\n\n"
        ) * 35
        result = build_pdf_bytes("Renderer regression test", content)
        self.assertTrue(result.startswith(b"%PDF-"))
        self.assertGreater(len(result), 8000)


if __name__ == "__main__":
    unittest.main()
