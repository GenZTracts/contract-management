"""Read a contract PDF and find its fields. See pdf_text.py and fields.py."""

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.extraction.fields import CONTRACT_TYPES, Fields, extract_fields
from app.extraction.pdf_text import ExtractionError, ocr_available, read_pdf_text

__all__ = [
    "CONTRACT_TYPES",
    "ExtractionError",
    "ExtractionResult",
    "extract_pdf",
    "ocr_available",
]

# The longest text kept for reviewers. A contract is a few pages; this is generous.
MAX_TEXT_CHARS = 200_000


@dataclass
class ExtractionResult:
    method: str
    page_count: int
    text: str
    fields: Fields

    def values(self) -> dict:
        """Field name -> value, ready for the database."""
        return {name: f.value for name, f in self.fields.findings.items()}

    def details_json(self) -> str:
        """Confidence and evidence per field, plus warnings, as JSON for the review page."""

        def plain(v):
            if isinstance(v, (date, Decimal)):
                return str(v)
            return v

        details = {
            name: {"confidence": f.confidence, "evidence": f.evidence, "value": plain(f.value)}
            for name, f in self.fields.findings.items()
        }
        dept = self.fields.department
        details["department"] = {
            "confidence": dept.confidence, "evidence": dept.evidence, "value": dept.value,
        }
        return json.dumps({"fields": details, "warnings": self.fields.warnings, "method": self.method})


def extract_pdf(path: Path, departments: list[str]) -> ExtractionResult:
    """Read the PDF at `path` and find its fields. Raises ExtractionError if unreadable."""
    pdf = read_pdf_text(path)
    fields = extract_fields(pdf.pages, departments)
    if pdf.method != "text":
        fields.warnings.insert(
            0, "This PDF was scanned, so its text was read by OCR. Check every field."
        )
    text = "\n\n".join(pdf.pages)[:MAX_TEXT_CHARS]
    return ExtractionResult(pdf.method, pdf.page_count, text, fields)
