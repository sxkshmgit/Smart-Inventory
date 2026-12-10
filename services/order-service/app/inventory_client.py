"""Calls to inventory-service: check the warehouse, check stock, take stock out, put stock back."""

import httpx
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.service_token import service_token


class NotEnoughStock(Exception):
    """inventory-service said there isn't enough stock for this product."""


async def get_warehouse(warehouse_id: str, token: str) -> dict | None:
    """Return the warehouse from inventory-service, or None if it doesn't exist.

    The user's own token is sent along, so inventory-service checks their permission as usual.
    """
    try:
        async with httpx.AsyncClient(base_url=settings.INVENTORY_SERVICE_URL, timeout=5) as client:
            response = await client.get(
                f"/inventory/warehouses/{warehouse_id}", headers={"Authorization": f"Bearer {token}"}
            )
    except httpx.HTTPError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Inventory service is not reachable")

    if response.status_code == status.HTTP_404_NOT_FOUND:
        return None
    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not check the warehouse")
    return response.json()


async def check_stock(warehouse_id: str, items: list[dict], token: str) -> list[dict]:
    """Ask inventory-service if the warehouse has enough stock for all items, in one call.

    items: [{"product_id": ..., "quantity": ...}]. Returns the items that are short
    ([{"product_id", "available", "requested"}]); an empty list means everything is available.
    """
    body = {"warehouse_id": warehouse_id, "items": items}
    try:
        async with httpx.AsyncClient(base_url=settings.INVENTORY_SERVICE_URL, timeout=5) as client:
            response = await client.post(
                "/inventory/stock/check", json=body, headers={"Authorization": f"Bearer {token}"}
            )
    except httpx.HTTPError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Inventory service is not reachable")

    if response.status_code == status.HTTP_400_BAD_REQUEST and response.json().get("detail") == "Warehouse not found":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Warehouse not found")
    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not check stock")
    return response.json()["shortages"]


async def _move(path: str, product_id: str, warehouse_id: str, quantity: int, remarks: str) -> None:
    """POST to /inventory/stock/in or /inventory/stock/out.

    Sent with order-service's own token: customers can place orders but can't move stock themselves.
    """
    body = {"product_id": product_id, "warehouse_id": warehouse_id, "quantity": quantity, "remarks": remarks}
    try:
        async with httpx.AsyncClient(base_url=settings.INVENTORY_SERVICE_URL, timeout=5) as client:
            response = await client.post(path, json=body, headers={"Authorization": f"Bearer {service_token()}"})
    except httpx.HTTPError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Inventory service is not reachable")

    if response.status_code == status.HTTP_201_CREATED:
        return
    if response.status_code == status.HTTP_400_BAD_REQUEST and response.json().get("detail") == "Not enough stock":
        raise NotEnoughStock(product_id)
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not update stock")


async def stock_out(product_id: str, warehouse_id: str, quantity: int, remarks: str) -> None:
    """Take stock out. Raises NotEnoughStock if the warehouse doesn't have enough."""
    await _move("/inventory/stock/out", product_id, warehouse_id, quantity, remarks)


async def stock_in(product_id: str, warehouse_id: str, quantity: int, remarks: str) -> None:
    """Put stock back (used when an order fails part-way or is cancelled)."""
    await _move("/inventory/stock/in", product_id, warehouse_id, quantity, remarks)
