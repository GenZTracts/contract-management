"""The Gifford theme: self-hosted fonts, logos and icons, and nothing loaded from outside the app."""
import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
STATIC = APP_DIR / "static"


def test_font_and_logo_files_exist():
    for weight in (400, 500, 600, 700):
        font = STATIC / "fonts" / f"LibreFranklin-{weight}.woff2"
        assert font.read_bytes()[:4] == b"wOF2"
    assert (STATIC / "fonts" / "OFL.txt").exists()  # the font's licence
    for logo in ("gifford-logo.png", "gifford-logo-white.png"):
        assert (STATIC / "img" / logo).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_browser_icons_exist_and_every_page_links_them():
    img = STATIC / "img"
    assert (img / "favicon.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"  # an ICO file
    for name in ("favicon-32x32.png", "apple-touch-icon.png"):
        assert (img / name).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    base = (APP_DIR / "templates" / "base.html").read_text()
    for name in ("favicon.ico", "favicon-32x32.png", "apple-touch-icon.png"):
        assert f"path='img/{name}'" in base, name  # the icon shows on every page, login included


def test_every_font_file_in_the_css_exists():
    css = (STATIC / "css" / "app.css").read_text()
    urls = re.findall(r'url\("\.\./([^"]+)"\)', css)
    assert urls
    for url in urls:
        assert (STATIC / url).exists(), url


def test_no_external_urls_in_css_or_templates():
    # Rule 2: the app runs unchanged inside the hospital, with no outside services.
    files = [STATIC / "css" / "app.css", *(APP_DIR / "templates").glob("*.html")]
    for path in files:
        text = path.read_text()
        assert not re.search(r'(?:src|href)="https?://', text), path.name
        assert not re.search(r"url\(\s*[\"']?https?://", text), path.name
        assert "googleapis" not in text and "typekit" not in text, path.name


def test_colours_are_defined_once_in_root():
    css = (STATIC / "css" / "app.css").read_text()
    root_start = css.index("\n:root {")
    root_end = css.index("\n}", root_start)
    outside = css[:root_start] + css[root_end:]
    outside = re.sub(r"/\*.*?\*/", "", outside, flags=re.S)
    # White and the header's translucent whites are the only literals allowed outside :root.
    literals = {c.lower() for c in re.findall(r"#[0-9a-fA-F]{3,6}\b", outside)} - {"#fff", "#ffffff"}
    assert literals == {"#d3e6da"}, literals
