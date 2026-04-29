from fastapi import Header, HTTPException

from app.config import settings


def require_brand_key(x_d2c_api_key: str | None = Header(default=None)) -> None:
    configured_key = settings.webhook_api_key
    if configured_key and configured_key != x_d2c_api_key:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing X-D2C-Api-Key header",
        )
