"""/suppliers endpoints: a supplier's business profile. Save (/me), list, get, update and delete.

Registration creates the supplier's login; this profile holds their business details.
Each supplier user has at most one profile, linked by user_id. A supplier saves it with
PUT /suppliers/me and can only change or delete their own; admin can change or delete any;
everyone can view them.

Each request model sits right above the route that uses it. Responses are the
Supplier model from db/model.py.
"""

import math

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.db import db_queries
from app.db.model import Address, Page, Supplier, SupplierStatus
from app.routes.deps import require_permission

router = APIRouter(tags=["Suppliers"])

PHONE = r"^\d{10,15}$"
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
GST = r"^[0-9A-Z]{15}$"


def _owner_id(user: dict) -> str | None:
    """Whose profile this user may change: None means any (admin)."""
    return None if user["role"] == "admin" else user["id"]


def _duplicate(error: db_queries.DuplicateSupplierError, name: str | None) -> HTTPException:
    """409 that says which value is already taken."""
    if error.field == "user_id":
        # Only when two saves of the same new profile arrive at the same moment.
        return HTTPException(status.HTTP_409_CONFLICT, "Your profile was just saved by another request; try again")
    return HTTPException(status.HTTP_409_CONFLICT, f"Supplier '{name}' already exists")


# ---------- my profile ----------
class ProfileBody(BaseModel):
    """Body of PUT /suppliers/me: the whole profile. user_id, status, created_by and the dates are set by the server."""

    # Trim spaces first: " Acme " is the same as "Acme".
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=200)
    contact_person: str = Field(min_length=2, max_length=100)
    phone: str = Field(pattern=PHONE, description="Digits only, e.g. 9876543210")
    email: str = Field(max_length=200, pattern=EMAIL)
    address: Address
    gst_number: str | None = Field(default=None, pattern=GST, description="15 characters, e.g. 07AAACA1234A1Z5")
    payment_terms: str | None = Field(default=None, max_length=50, description='e.g. "Net 30"')


def _only_suppliers(user: dict) -> None:
    if user["role"] != "supplier":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a supplier can have a supplier profile")


# Declared before /{supplier_id}, so "me" is never read as an id.
@router.get("/me", response_model=Supplier)
async def get_my_profile(user: dict = Depends(require_permission("supplier:read"))):
    _only_suppliers(user)
    supplier = await db_queries.get_by_user(user["id"])
    if supplier is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You don't have a supplier profile yet")
    return supplier


@router.put("/me", response_model=Supplier)
async def save_my_profile(data: ProfileBody, user: dict = Depends(require_permission("supplier:create"))):
    """Save my business profile: the first call creates it, later calls replace it."""
    _only_suppliers(user)
    # mode="json": the address becomes a plain dict, ready for MongoDB.
    try:
        return await db_queries.save_profile(user["id"], data.model_dump(mode="json"))
    except db_queries.DuplicateSupplierError as error:
        raise _duplicate(error, data.name)


# ---------- list ----------
@router.get("", response_model=Page[Supplier], dependencies=[Depends(require_permission("supplier:read"))])
async def list_suppliers(
    search: str | None = Query(None, max_length=100, description="Part of the name or contact person"),
    status: SupplierStatus | None = None,
    user_id: str | None = Query(None, description="The supplier's user id, e.g. an order's supplier_id"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    filters = {"search": search, "status": status, "user_id": user_id}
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
    """A supplier can only update their own profile; anyone else's is "not found". Admin can update any."""
    # Only the fields the client actually sent; a null means "no change".
    # mode="json": enums become plain strings, ready for MongoDB.
    fields = data.model_dump(mode="json", exclude_unset=True, exclude_none=True)
    if not fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing to update")
    try:
        supplier = await db_queries.update_supplier(supplier_id, fields, user["id"], _owner_id(user))
    except db_queries.DuplicateSupplierError as error:
        raise _duplicate(error, data.name)
    if supplier is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Supplier not found")
    return supplier


# ---------- delete ----------
@router.delete("/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_supplier(supplier_id: str, user: dict = Depends(require_permission("supplier:delete"))):
    """Hard delete. A supplier can only delete their own profile; admin can delete any."""
    if not await db_queries.delete_supplier(supplier_id, _owner_id(user)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Supplier not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
