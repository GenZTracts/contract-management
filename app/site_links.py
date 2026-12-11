"""Footer and help links that come from settings, not from code.

Set any of these in .env to a web address (https://...) or an email link
(mailto:...). A link that is not set is shown as plain text, so a page never
points at a made-up address.

    IT_SUPPORT_URL
"""

import os
from datetime import date

from app.templating import templates

NAMES = ("IT_SUPPORT_URL",)
ALLOWED_START = ("https://", "http://", "mailto:")


def site_link(name: str) -> str | None:
    """The address set for this link, or None if it is not set or not allowed.

    Only web and email addresses are allowed, so a setting can never become a
    javascript: link.
    """
    if name not in NAMES:
        return None
    value = os.environ.get(name, "").strip()
    return value if value.lower().startswith(ALLOWED_START) else None


templates.env.globals["site_link"] = site_link
templates.env.globals["current_year"] = lambda: date.today().year
