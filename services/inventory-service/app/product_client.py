"""Calls to product-service. The only place this service talks to another service."""

import httpx
from fastapi import HTTPException, status

from app.core.config import settings


async def get_active_product(product_id: str, token: str) -> dict | None:
    """Return the product from product-service, or None if it doesn't exist or is inactive.

    The user's own token is sent along, so product-service checks their permission as usual.
    """
    try:
        async with httpx.AsyncClient(base_url=settings.PRODUCT_SERVICE_URL, timeout=5) as client:
            response = await client.get(f"/products/{product_id}", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Product service is not reachable")

    if response.status_code == status.HTTP_404_NOT_FOUND:
        return None
    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not check the product")

    product = response.json()
    return product if product["status"] == "active" else None
