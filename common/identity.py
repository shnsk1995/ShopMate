"""Who is logged in, as far as the model is allowed to know."""
from __future__ import annotations

import re

_EMAIL_OK = re.compile(r"^[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,190}$")


def clean_email(value) -> str | None:
    """Only a plain address goes to the model: no spaces, brackets or other characters that could carry instructions."""
    return value if isinstance(value, str) and len(value) <= 254 and _EMAIL_OK.match(value) else None
