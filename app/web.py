"""Shared web setup: the template engine and its filters, and where PDFs are stored.

app/main.py and app/uploads.py both use these, so they live here instead of in main.
"""

import os
from datetime import date
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app import auth

APP_NAME = "Gifford HealthCare Contract Management System"
# The header logo already says Gifford, so the header shows only this part.
APP_SUBTITLE = "Contract Management System"
APP_DIR = Path(__file__).parent
DEFAULT_PDF_BASE_DIR = APP_DIR.parent / "sample_contracts"

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# fixed names, so the server locale never matters


def display_date(value: date | None) -> str:
    """The one place the display format is defined: 'Dec 31, 2026'.

    Display only. Sorting and category rules use the real dates in the database.
    """
    if value is None:
        return ""
    return f"{MONTHS[value.month - 1]} {value.day}, {value.year}"


templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.globals["APP_NAME"] = APP_NAME
templates.env.globals["APP_SUBTITLE"] = APP_SUBTITLE
templates.env.globals["csrf_token"] = auth.csrf_token
templates.env.filters["money"] = lambda v: f"${v:,.2f}"
templates.env.filters["display_date"] = display_date


def pdf_base_dir() -> Path:
    """The folder PDFs are read from: PDF_BASE_DIR, or sample_contracts if unset.

    Read on every call. A relative value is relative to the project folder.
    Uploaded PDFs are stored under its uploads/ subfolder.
    """
    value = os.environ.get("PDF_BASE_DIR", "").strip()
    if not value:
        return DEFAULT_PDF_BASE_DIR
    path = Path(value)
    return path if path.is_absolute() else APP_DIR.parent / path


def safe_pdf_path(stored_path: str | None) -> Path | None:
    """The file for a stored relative path, or None if it is unsafe or missing."""
    if not stored_path:
        return None
    if "\\" in stored_path or "\0" in stored_path or ".." in stored_path:
        return None
    if stored_path.startswith("/") or stored_path[1:2] == ":":
        return None  # absolute, or a Windows drive path such as C:/x
    if any(part in ("", ".") for part in stored_path.split("/")):
        return None
    base = pdf_base_dir().resolve()
    target = (base / stored_path).resolve()  # follows symlinks
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return target
