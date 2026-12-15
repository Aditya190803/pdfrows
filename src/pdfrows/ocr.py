"""Optional OCR for scanned / image-only pages, using the Tesseract program.

Nothing here is used unless OCR is switched on (``ocr=True`` / ``--ocr``). It needs the
``tesseract`` executable on PATH (or ``PDFROWS_TESSERACT`` pointing to it):

    Debian/Ubuntu:  sudo apt install tesseract-ocr
    macOS:          brew install tesseract
    Windows:        https://github.com/UB-Mannheim/tesseract/wiki

The page is rendered to an image (pypdfium2, already installed with pdfplumber), Tesseract
returns each word with its box, and the boxes go through the same rules-based table
detection as text PDFs. Tesseract runs locally; nothing is uploaded anywhere.
"""
from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess

DPI = 300
# Largest image a page is rendered to for OCR (an A2 page at 300 DPI is about 35 million
# pixels). A PDF can declare a page of 200 x 200 inches, which at 300 DPI would need
# several GB of memory; such pages are rendered at a lower resolution instead.
MAX_PIXELS = 40_000_000


def tesseract_cmd() -> str | None:
    cmd = os.environ.get("PDFROWS_TESSERACT")
    if cmd:
        return cmd if (os.path.isfile(cmd) or shutil.which(cmd)) else None
    return shutil.which("tesseract")


def available() -> bool:
    return tesseract_cmd() is not None


def ocr_page(pdf_bytes: bytes, page_index: int, *, password: str | None = None,
             lang: str = "eng", dpi: int = DPI, timeout: float = 120) -> list[dict]:
    """OCR one page. Returns pdfplumber-style words: {text, x0, x1, top, bottom} in PDF points."""
    from .extractor import ExtractionError

    cmd = tesseract_cmd()
    if cmd is None:
        raise ExtractionError(
            "OCR needs the Tesseract program, which was not found. Install it "
            "(e.g. 'apt install tesseract-ocr' or 'brew install tesseract') or set PDFROWS_TESSERACT.")
    png, scale = _render(pdf_bytes, page_index, password, dpi)
    env = dict(os.environ, OMP_THREAD_LIMIT="1")   # deterministic, and polite on servers
    try:
        proc = subprocess.run(
            [cmd, "stdin", "stdout", "-l", lang, "--psm", "6", "-c", "preserve_interword_spaces=1", "tsv"],
            input=png, capture_output=True, timeout=timeout, env=env, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ExtractionError(f"OCR timed out on page {page_index + 1}.") from exc
    except OSError as exc:
        raise ExtractionError(f"Could not run Tesseract: {exc}") from exc
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ExtractionError(f"Tesseract failed on page {page_index + 1}: {msg[-1] if msg else 'unknown error'}")
    return parse_tsv(proc.stdout.decode("utf-8", "replace"), scale)


def _render(pdf_bytes: bytes, page_index: int, password: str | None, dpi: int) -> tuple[bytes, float]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf_bytes, password=password or None)
    try:
        page = doc[page_index]
        scale = render_scale(*page.get_size(), dpi)
        img = page.render(scale=scale, grayscale=True).to_pil()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), scale
    finally:
        doc.close()


def render_scale(width_pt: float, height_pt: float, dpi: int = DPI, max_pixels: int = MAX_PIXELS) -> float:
    """Pixels per PDF point for rendering: dpi / 72, lowered so the image stays within max_pixels."""
    scale = dpi / 72
    area = max(1.0, float(width_pt)) * max(1.0, float(height_pt))
    if area * scale * scale > max_pixels:
        scale = (max_pixels / area) ** 0.5
    return scale


def parse_tsv(tsv: str, scale: float, min_conf: float = 30.0) -> list[dict]:
    words = []
    reader = csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE)
    for r in reader:
        text = (r.get("text") or "").strip()
        if r.get("level") != "5" or not text:
            continue
        try:
            conf = float(r.get("conf") or -1)
            left, top, width, height = (int(r[k]) for k in ("left", "top", "width", "height"))
        except (TypeError, ValueError):
            continue
        if conf < min_conf and not any(ch.isalnum() for ch in text):
            continue
        words.append({"text": text, "x0": left / scale, "x1": (left + width) / scale,
                      "top": top / scale, "bottom": (top + height) / scale})
    return words
