"""Render docs/paper.md to docs/paper.pdf.

    pip install -r docs/requirements.txt   # markdown + weasyprint
    python docs/build_pdf.py
"""
from pathlib import Path

import markdown
from weasyprint import HTML

HERE = Path(__file__).resolve().parent

CSS = """
@page {
  size: letter; margin: 1.7cm 1.9cm 1.9cm;
  @bottom-center { content: counter(page); font: 8.5pt 'DejaVu Sans'; color: #666; }
}
html { font: 9.8pt/1.38 'DejaVu Serif', 'Noto Serif', 'Noto Serif CJK SC', serif; color: #191919; }
h1 { font: bold 19pt/1.2 'DejaVu Sans', sans-serif; margin: 0 0 4pt; }
h1 + p { margin-top: 0; }
h2 { font: bold 12.5pt 'DejaVu Sans', sans-serif; margin: 16pt 0 5pt; break-after: avoid; }
h3 { font: bold 10.5pt 'DejaVu Sans', sans-serif; margin: 11pt 0 3pt; break-after: avoid; }
p, li { text-align: left; hyphens: auto; }
ul, ol { padding-left: 16pt; }
li { margin: 2pt 0; }
a { color: #1757ac; text-decoration: none; }
code { font: 8.6pt 'DejaVu Sans Mono', 'Noto Sans Mono CJK SC', monospace; background: #f3f3f3;
       padding: 0 2pt; border-radius: 2pt; }
pre { background: #f3f3f3; padding: 6pt 8pt; border-radius: 3pt; break-inside: avoid;
      white-space: pre-wrap; }
pre code { background: none; padding: 0; font-size: 8pt; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 8.4pt;
        line-height: 1.3; break-inside: avoid; }
th { font-family: 'DejaVu Sans', sans-serif; text-align: left; border-bottom: 1.2pt solid #191919;
     padding: 3pt 4pt; }
td { border-bottom: 0.5pt solid #d6d6d6; padding: 2.5pt 4pt; vertical-align: top; }
img { max-width: 92%; max-height: 8.1cm; display: block; margin: 6pt auto 2pt; }
p:has(> img) { break-inside: avoid; }
#references + ol { font-size: 8.4pt; line-height: 1.3; }
.tcap { break-after: avoid; margin-bottom: 2pt; }
p:has(> img) + p { margin-top: 0; }
blockquote { margin: 6pt 0; padding-left: 9pt; border-left: 2pt solid #9dc8f7; color: #333; }
"""


def main():
    text = (HERE / "paper.md").read_text(encoding="utf-8")
    body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists", "attr_list"])
    html = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>ReelBench: One Movie Dataset, Three Database Engines</title><meta name='author' content='Marcus Arnett'>"
            f"<style>{CSS}</style></head><body>{body}</body></html>")
    HTML(string=html, base_url=str(HERE)).write_pdf(HERE / "paper.pdf")
    print("wrote", HERE / "paper.pdf")


if __name__ == "__main__":
    main()
