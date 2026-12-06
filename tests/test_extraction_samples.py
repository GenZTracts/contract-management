"""The extractor on the 20 synthetic sample PDFs, compared with answer_key.csv.

Text PDFs always run. Scanned PDFs need Tesseract and OCRmyPDF; without them those
tests are skipped (the CI or a fresh machine still runs everything else).
"""

import csv
from pathlib import Path

import pytest

from app.extraction import ExtractionError, extract_pdf, ocr_available
from scripts.evaluate_extraction import ANSWER_KEY, SAMPLES, expected

ROWS = list(csv.DictReader(ANSWER_KEY.open(newline="", encoding="utf-8")))
DEPARTMENTS = sorted({r["department"] for r in ROWS})
# The generator's scanned positions (scripts/generate_sample_contracts.py SCANNED).
SCANNED = {"c02", "c05", "c09", "c12", "c16", "c19"}
needs_ocr = pytest.mark.skipif(not ocr_available(), reason="Tesseract is not installed")


def _check(row):
    result = extract_pdf(SAMPLES / row["filename"], DEPARTMENTS)
    got = result.values()
    got["department"] = result.fields.department.value
    want = expected(row)
    assert {k: got[k] for k in want} == want
    return result


@pytest.mark.parametrize(
    "row", [r for r in ROWS if r["filename"][:3] not in SCANNED], ids=lambda r: r["filename"][:3]
)
def test_text_samples_match_the_answer_key(row):
    result = _check(row)

    assert result.method == "text"
    assert all(f.confidence == "high" for k, f in result.fields.findings.items() if k != "end_date")


@needs_ocr
@pytest.mark.parametrize(
    "row", [r for r in ROWS if r["filename"][:3] in SCANNED], ids=lambda r: r["filename"][:3]
)
def test_scanned_samples_match_the_answer_key(row):
    result = _check(row)

    assert result.method == "ocr"
    assert "scanned" in result.fields.warnings[0]


@needs_ocr
def test_handwriting_or_unreadable_scan_leaves_fields_for_the_reviewer(tmp_path):
    from PIL import Image, ImageDraw

    img = Image.new("L", (1700, 2200), 255)
    draw = ImageDraw.Draw(img)
    for i in range(40):  # loose scribbles, nothing OCR can read as words
        y = 200 + i * 45
        draw.line([(150 + (i * 37) % 200, y), (1500 - (i * 53) % 300, y + 25)], fill=0, width=3)
    path = tmp_path / "scribbles.pdf"
    img.save(path, resolution=200)

    result = extract_pdf(path, DEPARTMENTS)

    assert result.method == "ocr"
    assert result.fields.findings["counterparty"].value is None
    assert result.fields.findings["start_date"].value is None
    assert any("handwritten" in w for w in result.fields.warnings)


def test_a_file_that_is_not_a_pdf_is_an_extraction_error(tmp_path):
    path = tmp_path / "fake.pdf"
    path.write_bytes(b"%PDF-1.4 this is not really a pdf")

    with pytest.raises(ExtractionError):
        extract_pdf(path, DEPARTMENTS)


def test_samples_folder_exists():
    assert Path(SAMPLES).is_dir() and len(ROWS) == 20
