"""
TRAI DND (Do Not Disturb) registry check before outbound voice calls.

If trai_dnd_api_key is set in .env, the system checks the number against a
licensed DND scrubbing provider before placing any Bolna call.

Fails open — if the API is unreachable, calls are allowed through. This
prevents the DND check from silently blocking legitimate calls during
provider outages. Log the error so ops can investigate.

To enable: set TRAI_DND_API_KEY in .env and replace the URL below with
your licensed scrubbing provider (e.g. Kaleyra, Route Mobile, Tanla).
"""

import httpx

from app.config import settings


def is_on_dnd(phone: str) -> bool:
    """
    Return True if the phone number is registered on the TRAI DND list.
    Return False if DND check is disabled or the API is unreachable.
    """
    if not settings.trai_dnd_api_key:
        return False

    try:
        r = httpx.get(
            "https://api.your-dnd-provider.com/v1/check",
            params={"number": phone, "api_key": settings.trai_dnd_api_key},
            timeout=3.0,
        )
        r.raise_for_status()
        return bool(r.json().get("dnd", False))
    except Exception as exc:
        print(f"[dnd_check] API error for {phone}: {exc} — allowing call (fail open)")
        return False
