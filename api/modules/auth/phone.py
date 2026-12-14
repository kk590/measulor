from __future__ import annotations
"""Normalize and validate phone numbers (India-first, E.164-friendly)."""

import re

_NON_DIGIT = re.compile(r"\D+")


def normalize_phone(raw: str, default_region: str = "IN") -> str | None:
    """Return E.164-ish phone (+XXXXXXXX) or None if invalid."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    digits = _NON_DIGIT.sub("", text)
    if not digits:
        return None
    if digits.startswith("00"):
        digits = digits[2:]
    if default_region.upper() == "IN":
        if len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        if len(digits) == 12 and digits.startswith("91"):
            return "+" + digits
        if len(digits) == 10 and digits[0] in "6789":
            return "+91" + digits
        if len(digits) >= 10 and digits.startswith("91") and len(digits) == 12:
            return "+" + digits
    if 8 <= len(digits) <= 15:
        return "+" + digits
    return None


def mask_phone(phone: str) -> str:
    digits = _NON_DIGIT.sub("", phone or "")
    if len(digits) < 4:
        return "****"
    return "\u2022\u2022\u2022\u2022" + digits[-4:]
