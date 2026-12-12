"""Read the text of a scanned PDF with Tesseract.

Each page is drawn to an image (pypdfium2) and read by the Tesseract program, which
runs on the hospital's own server: no outside service is used. The program is found
from the TESSERACT_CMD environment variable, else from the PATH, else from the usual
Windows install folder. When it is not installed, ocr_text returns "" and the person
types the fields, as before.
"""

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pypdfium2

log = logging.getLogger(__name__)

MAX_PAGES = 50
DPI = 200
PAGE_TIMEOUT_SECONDS = 60
WINDOWS_DEFAULT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def tesseract_command() -> str | None:
    """The Tesseract program to run, or None when it is not installed."""
    for candidate in (os.environ.get("TESSERACT_CMD"), shutil.which("tesseract")):
        if candidate and Path(candidate).is_file():
            return candidate
        if candidate and shutil.which(candidate):
            return shutil.which(candidate)
    return WINDOWS_DEFAULT if Path(WINDOWS_DEFAULT).is_file() else None


def ocr_pages(data: bytes) -> list[list[str]]:
    """The lines of text found on each page of a scanned PDF; [] when OCR is not
    available or finds nothing. Never raises for a page it cannot read."""
    command = tesseract_command()
    if command is None:
        log.warning("Tesseract is not installed; a scanned PDF cannot be read.")
        return []
    pages: list[str] = []
    pdf = pypdfium2.PdfDocument(data)
    try:
        with tempfile.TemporaryDirectory() as folder:
            for number in range(min(len(pdf), MAX_PAGES)):
                image = pdf[number].render(scale=DPI / 72).to_pil().convert("L")
                path = Path(folder) / f"page{number}.png"
                image.save(path)
                try:
                    done = subprocess.run(
                        [command, str(path), "stdout", "--psm", "4"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=PAGE_TIMEOUT_SECONDS,
                        check=True,
                    )
                except (subprocess.SubprocessError, OSError):
                    log.warning("OCR failed on page %s", number + 1, exc_info=True)
                    continue
                pages.append(done.stdout)
    finally:
        pdf.close()
    return [[" ".join(line.split()) for line in page.splitlines() if line.strip()] for page in pages]


def ocr_text(data: bytes) -> str:
    """All the text found on a scanned PDF: one line of the page per line, and a form
    feed between pages. "" when OCR is not available or finds nothing."""
    return "\f".join("\n".join(page) for page in ocr_pages(data))
