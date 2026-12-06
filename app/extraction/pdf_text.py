"""Read the text of a PDF. Text PDFs are read directly; scanned pages go through OCR.

pdfplumber reads PDFs that contain real text. A page with almost no text is treated as
a scanned image: OCRmyPDF (which runs Tesseract) straightens it, finds the text and
writes a searchable copy, which pdfplumber then reads. Only pages without text are
OCRed (--skip-text), so a mixed PDF keeps its real text.

OCRmyPDF runs as a separate process (python -m ocrmypdf) with a time limit. That works
the same on Windows and macOS and keeps a slow or stuck OCR away from the web server.
"""

import logging
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pdfplumber

log = logging.getLogger(__name__)

# A page with fewer readable characters than this is treated as a scanned image.
MIN_TEXT_CHARS = 40
OCR_TIMEOUT_SECONDS = 600
MAX_PAGES = 50


class ExtractionError(Exception):
    """The PDF could not be read. The message is safe to show to the uploader."""


@dataclass
class PdfText:
    pages: list[str]
    method: str  # text, ocr or mixed

    @property
    def page_count(self) -> int:
        return len(self.pages)


def _read_pages(path: Path) -> list[str]:
    try:
        with pdfplumber.open(path) as pdf:
            return [page.extract_text() or "" for page in pdf.pages]
    except Exception as exc:  # pdfminer raises many kinds of errors for broken files
        raise ExtractionError("The file could not be opened as a PDF.") from exc


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None


def _run_ocr(source: Path, target: Path) -> None:
    if not ocr_available():
        raise ExtractionError(
            "This PDF is a scanned image and OCR (Tesseract) is not installed on the server."
        )
    command = [
        sys.executable, "-m", "ocrmypdf",
        "--skip-text",        # only pages that have no text
        "--rotate-pages",     # fix pages scanned sideways or upside down
        "--deskew",           # straighten slightly tilted scans
        "--output-type", "pdf",
        "--optimize", "0",
        "--language", "eng",
        "--quiet",
        str(source), str(target),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=OCR_TIMEOUT_SECONDS, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise ExtractionError("OCR took too long and was stopped.") from exc
    if result.returncode != 0:
        log.error("ocrmypdf failed (%s): %s", result.returncode, result.stderr[-2000:])
        raise ExtractionError("OCR could not read this PDF.")


def read_pdf_text(path: Path) -> PdfText:
    """The text of every page, using OCR for pages that have no text."""
    pages = _read_pages(path)
    if not pages:
        raise ExtractionError("The PDF has no pages.")
    if len(pages) > MAX_PAGES:
        raise ExtractionError(f"The PDF has {len(pages)} pages; the limit is {MAX_PAGES}.")
    scanned = [i for i, text in enumerate(pages) if len(text.strip()) < MIN_TEXT_CHARS]
    if not scanned:
        return PdfText(pages, "text")
    with tempfile.TemporaryDirectory() as tmp:
        ocr_copy = Path(tmp) / "ocr.pdf"
        _run_ocr(path, ocr_copy)
        ocr_pages = _read_pages(ocr_copy)
    for i in scanned:
        if i < len(ocr_pages):
            pages[i] = ocr_pages[i]
    method = "ocr" if len(scanned) == len(pages) else "mixed"
    return PdfText(pages, method)
