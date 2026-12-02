"""Input validation and identifiers, independent of any storage concern."""
from __future__ import annotations

import re
from datetime import datetime, timezone

ID = re.compile(r"[a-f0-9]{32}")
TOKEN = re.compile(r"[a-f0-9]{48}")
COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def require_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("expected a 32-character hexadecimal ID")
    return value


def require_token(value):
    """A share token is the 32-hex conversation id plus a 16-hex nonce."""
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise ValueError("expected a 48-character hexadecimal share token")
    require_id(value[:32])
    return value


def require_text(value):
    """Reject characters XML 1.0 cannot carry (binary data is out of scope)."""
    if not isinstance(value, str) or any(
        not (ord(c) in (9, 10, 13) or 32 <= ord(c) <= 0xD7FF
             or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF)
        for c in value
    ):
        raise ValueError("expected XML 1.0 text")
    return value


def require_title(value):
    value = require_text(value).strip()
    if not 1 <= len(value) <= 160:
        raise ValueError("title must contain 1 to 160 characters")
    return value


def require_name(value):
    value = require_text(value).strip()
    if not 1 <= len(value) <= 40:
        raise ValueError("persona name must contain 1 to 40 characters")
    return value


def require_avatar(value):
    """Avatars are short text tokens (emoji or initials), never binary files."""
    value = require_text(value).strip()
    if not 1 <= len(value) <= 8:
        raise ValueError("avatar must contain 1 to 8 characters")
    return value


def require_color(value):
    if not isinstance(value, str) or not COLOR.fullmatch(value):
        raise ValueError("color must be a #RRGGBB hex string")
    return value.upper()


def require_description(value):
    value = require_text(value)
    if len(value) > 500:
        raise ValueError("description must not exceed 500 characters")
    return value


def require_choice(value, choices, label):
    if value not in choices:
        raise ValueError(f"invalid {label}")
    return value
