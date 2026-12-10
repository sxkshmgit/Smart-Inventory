"""/inventory/warehouses endpoints: create, list, get and delete. Warehouses can't be renamed.

Each request model sits right above the route that uses it. Responses are the
Warehouse model from db/model.py.
"""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.db import db_queries
from app.db.model import Warehouse
from app.routes.deps import owner_id, require_permission

router = APIRouter(tags=["Warehouses"])


# ---------- create ----------
class WarehouseCreate(BaseModel):
    """Body of POST /inventory/warehouses."""

    # Trim spaces first: " Delhi " is the same as "Delhi".
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100)
    location: str = Field(min_length=2, max_length=300, description="Address or city")


@router.post("", response_model=Warehouse, status_code=status.HTTP_201_CREATED)
async def create_warehouse(data: WarehouseCreate, user: dict = Depends(require_permission("warehouse:create"))):
    warehouse = Warehouse(name=data.name, location=data.location, created_by=user["id"])
    try:
        return await db_queries.create_warehouse(warehouse)
    except db_queries.DuplicateWarehouseError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Warehouse '{data.name}' already exists")


# ---------- list ----------
@router.get("", response_model=list[Warehouse], dependencies=[Depends(require_permission("inventory:read"))])
async def list_warehouses():
    return await db_queries.list_warehouses()


# ---------- get ----------
@router.get(
    "/{warehouse_id}", response_model=Warehouse, dependencies=[Depends(require_permission("inventory:read"))]
)
async def get_warehouse(warehouse_id: str):
    warehouse = await db_queries.get_warehouse(warehouse_id)
    if warehouse is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Warehouse not found")
    return warehouse


# ---------- delete ----------
@router.delete("/{warehouse_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_warehouse(warehouse_id: str, user: dict = Depends(require_permission("warehouse:delete"))):
    """Hard delete: the warehouse is removed, but only if it holds no stock.

    A supplier can only delete their own warehouse; anyone else's is "not found".
    """
    if await db_queries.get_warehouse(warehouse_id, owner_id(user)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Warehouse not found")

    in_stock = await db_queries.count_stock_in_warehouse(warehouse_id)
    if in_stock:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Warehouse still holds stock of {in_stock} product(s)")

    if not await db_queries.delete_warehouse(warehouse_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Warehouse not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
