"""A short-lived token order-service uses for its own calls to inventory-service.

Customers place orders but must not be able to move stock themselves, so the stock
in/out done for an order is sent with this token instead of the customer's.
"""

from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings


def service_token() -> str:
    """A 60-second token that can read products and move stock, signed like auth-service tokens."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": "order-service",
        "role": "service",
        "type": "access",
        "permissions": ["product:read", "inventory:move"],
        "iat": now,
        "exp": now + timedelta(seconds=60),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
