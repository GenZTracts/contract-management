from app import main

CSS = main.APP_DIR / "static" / "css"


def test_refine_stylesheet_is_loaded_last_and_served():
    from fastapi.testclient import TestClient

    from app import main as app_main

    page = TestClient(app_main.app).get("/")
    html = page.text
    assert html.index("css/features.css") < html.index("css/refine.css")
    assert TestClient(app_main.app).get("/static/css/refine.css").status_code == 200


def test_refine_stylesheet_is_self_contained():
    css = (CSS / "refine.css").read_text(encoding="utf-8")
    assert "@import" not in css and "http" not in css.replace("https://", "")


def test_body_text_is_regular_weight_and_headings_are_bold():
    css = (CSS / "refine.css").read_text(encoding="utf-8")
    assert "font-weight: 400;" in css.split("body {")[1].split("}")[0]
    assert "font-weight: 600" in css


def test_dark_mode_sets_readable_ink_and_muted_colors():
    css = (CSS / "refine.css").read_text(encoding="utf-8")
    dark = css.split('[data-theme="dark"] {')[1].split("}")[0]
    assert "--ink: #f3f5f7" in dark and "--muted: #9aa7b3" in dark
