"""
Phone number normalisation.

Converts any Indian phone input to E.164 format (+91XXXXXXXXXX).
Returns None if the number is clearly invalid (landline, wrong length, etc).
"""

import re

_DIGITS_ONLY = re.compile(r"[^\d]")
_INDIAN_MOBILE = re.compile(r"^[6-9]\d{9}$")


def normalise(raw: str | None, default_country_code: str = "91") -> str | None:
    """
    Normalise any phone input to E.164 (+91XXXXXXXXXX).

    Handles common variations from Shopify / WooCommerce:
      9876543210          → +919876543210
      09876543210         → +919876543210
      919876543210        → +919876543210
      +91 987 654 3210    → +919876543210
      91-9876543210       → +919876543210
      +919876543210       → +919876543210  (already correct)

    Returns None for:
      - Empty / None input
      - Landlines (starts with 0-5 after stripping country code)
      - Wrong length
      - Non-numeric garbage
    """
    if not raw:
        return None

    digits = _DIGITS_ONLY.sub("", raw)

    # Strip leading zeros (STD-style: 09876...)
    if digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]

    # Strip country code 91 if present
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]

    # At this point we expect exactly 10 digits
    if len(digits) != 10:
        return None

    if not _INDIAN_MOBILE.match(digits):
        return None

    return f"+{default_country_code}{digits}"
