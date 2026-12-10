"""/inventory stock endpoints: stock in, stock out, the stock list and the history (movements).

Each request model sits right above the route that uses it. Responses are the
Stock and Movement models from db/model.py.
"""

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.db import db_queries
from app.db.model import Movement, MovementType, Page, Stock
from app.product_client import get_active_product
from app.routes.deps import owner_id, require_permission

router = APIRouter(tags=["Stock"])


# ---------- stock in / out ----------
class StockChange(BaseModel):
    """Body of POST /inventory/stock/in and /inventory/stock/out."""

    model_config = ConfigDict(str_strip_whitespace=True)

    product_id: str = Field(min_length=1, description="Id from GET /products")
    warehouse_id: str = Field(min_length=1, description="Id from GET /inventory/warehouses")
    quantity: int = Field(ge=1, le=1_000_000)
    remarks: str | None = Field(default=None, max_length=300)


async def _check_product_and_warehouse(data: StockChange, user: dict) -> None:
    """Both must exist before stock can change: 400 otherwise.

    A supplier can only move stock in their own warehouse; anyone else's is "not found".
    """
    if await db_queries.get_warehouse(data.warehouse_id, owner_id(user)) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Warehouse not found")
    if await get_active_product(data.product_id, user["token"]) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Product not found or inactive")


async def _record(data: StockChange, user: dict, type: MovementType, quantity_after: int) -> Movement:
    """Write the history entry for this change."""
    movement = Movement(
        product_id=data.product_id,
        warehouse_id=data.warehouse_id,
        type=type,
        quantity=data.quantity,
        quantity_after=quantity_after,
        remarks=data.remarks,
        performed_by=user["id"],
    )
    return await db_queries.add_movement(movement)


@router.post("/stock/in", response_model=Movement, status_code=status.HTTP_201_CREATED)
async def stock_in(data: StockChange, user: dict = Depends(require_permission("inventory:move"))):
    await _check_product_and_warehouse(data, user)
    stock = await db_queries.stock_in(data.product_id, data.warehouse_id, data.quantity)
    return await _record(data, user, MovementType.IN, stock.quantity)


@router.post("/stock/out", response_model=Movement, status_code=status.HTTP_201_CREATED)
async def stock_out(data: StockChange, user: dict = Depends(require_permission("inventory:move"))):
    await _check_product_and_warehouse(data, user)
    stock = await db_queries.stock_out(data.product_id, data.warehouse_id, data.quantity)
    if stock is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Not enough stock")
    return await _record(data, user, MovementType.OUT, stock.quantity)


# ---------- stock check ----------
class StockCheckItem(BaseModel):
    product_id: str = Field(min_length=1, description="Id from GET /products")
    quantity: int = Field(ge=1, le=1_000_000)


class StockCheck(BaseModel):
    """Body of POST /inventory/stock/check."""

    model_config = ConfigDict(str_strip_whitespace=True)

    warehouse_id: str = Field(min_length=1, description="Id from GET /inventory/warehouses")
    items: list[StockCheckItem] = Field(min_length=1, max_length=50)


@router.post("/stock/check", dependencies=[Depends(require_permission("inventory:read"))])
async def check_stock(data: StockCheck):
    """Is there enough stock for all these items? Only reads: nothing is taken out.

    Returns the items that are short. An empty list means everything is available.
    """
    if await db_queries.get_warehouse(data.warehouse_id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Warehouse not found")

    levels = await db_queries.stock_levels(data.warehouse_id, [item.product_id for item in data.items])
    shortages = [
        {"product_id": item.product_id, "available": levels.get(item.product_id, 0), "requested": item.quantity}
        for item in data.items
        if levels.get(item.product_id, 0) < item.quantity
    ]
    return {"shortages": shortages}


# ---------- stock list ----------
@router.get("/stock", response_model=Page[Stock], dependencies=[Depends(require_permission("inventory:read"))])
async def list_stock(
    product_id: str | None = None,
    warehouse_id: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    filters = {"product_id": product_id, "warehouse_id": warehouse_id}
    total = await db_queries.count_stock(**filters)
    return {
        "items": await db_queries.list_stock(skip=(page - 1) * page_size, limit=page_size, **filters),
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": math.ceil(total / page_size),
    }


# ---------- history ----------
@router.get("/movements", response_model=Page[Movement], dependencies=[Depends(require_permission("inventory:read"))])
async def list_movements(
    product_id: str | None = None,
    warehouse_id: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    filters = {"product_id": product_id, "warehouse_id": warehouse_id}
    total = await db_queries.count_movements(**filters)
    return {
        "items": await db_queries.list_movements(skip=(page - 1) * page_size, limit=page_size, **filters),
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": math.ceil(total / page_size),
    }
