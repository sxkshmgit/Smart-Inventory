"""/suppliers endpoints: create, list, get and update. Suppliers are never deleted, only made inactive.

Each request model sits right above the route that uses it. Responses are the
Supplier model from db/model.py.
"""

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.db import db_queries
from app.db.model import Address, Page, Supplier, SupplierStatus
from app.routes.deps import require_permission

router = APIRouter(tags=["Suppliers"])

PHONE = r"^\d{10,15}$"
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
GST = r"^[0-9A-Z]{15}$"


# ---------- create ----------
class SupplierCreate(BaseModel):
    """Body of POST /suppliers. status, created_by and the dates are set by the server."""

    # Trim spaces first: " Acme " is the same as "Acme".
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=200)
    contact_person: str = Field(min_length=2, max_length=100)
    phone: str = Field(pattern=PHONE, description="Digits only, e.g. 9876543210")
    email: str = Field(max_length=200, pattern=EMAIL)
    address: Address
    gst_number: str | None = Field(default=None, pattern=GST, description="15 characters, e.g. 07AAACA1234A1Z5")
    payment_terms: str | None = Field(default=None, max_length=50, description='e.g. "Net 30"')


@router.post("", response_model=Supplier, status_code=status.HTTP_201_CREATED)
async def create_supplier(data: SupplierCreate, user: dict = Depends(require_permission("supplier:create"))):
    supplier = Supplier(**data.model_dump(), created_by=user["id"], updated_by=user["id"])
    try:
        return await db_queries.create_supplier(supplier)
    except db_queries.DuplicateSupplierError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Supplier '{data.name}' already exists")


# ---------- list ----------
@router.get("", response_model=Page[Supplier], dependencies=[Depends(require_permission("supplier:read"))])
async def list_suppliers(
    search: str | None = Query(None, max_length=100, description="Part of the name or contact person"),
    status: SupplierStatus | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    filters = {"search": search, "status": status}
    total = await db_queries.count_suppliers(**filters)
    return {
        "items": await db_queries.list_suppliers(skip=(page - 1) * page_size, limit=page_size, **filters),
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": math.ceil(total / page_size),
    }


# ---------- get ----------
@router.get("/{supplier_id}", response_model=Supplier, dependencies=[Depends(require_permission("supplier:read"))])
async def get_supplier(supplier_id: str):
    supplier = await db_queries.get_supplier(supplier_id)
    if supplier is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Supplier not found")
    return supplier


# ---------- update ----------
class SupplierUpdate(BaseModel):
    """Body of PATCH /suppliers/{id}. Send only the fields to change; status "inactive" deactivates."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=2, max_length=200)
    contact_person: str | None = Field(default=None, min_length=2, max_length=100)
    phone: str | None = Field(default=None, pattern=PHONE)
    email: str | None = Field(default=None, max_length=200, pattern=EMAIL)
    address: Address | None = None
    gst_number: str | None = Field(default=None, pattern=GST)
    payment_terms: str | None = Field(default=None, max_length=50)
    status: SupplierStatus | None = None


@router.patch("/{supplier_id}", response_model=Supplier)
async def update_supplier(
    supplier_id: str, data: SupplierUpdate, user: dict = Depends(require_permission("supplier:update"))
):
    # Only the fields the client actually sent; a null means "no change".
    # mode="json": enums become plain strings, ready for MongoDB.
    fields = data.model_dump(mode="json", exclude_unset=True, exclude_none=True)
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to update")
    try:
        supplier = await db_queries.update_supplier(supplier_id, fields, user["id"])
    except db_queries.DuplicateSupplierError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Supplier '{data.name}' already exists")
    if supplier is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Supplier not found")
    return supplier
