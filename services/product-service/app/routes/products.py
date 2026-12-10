"""/products endpoints and their business rules.

Every route is protected by a permission carried in the token.
Each request model sits right above the route that uses it. Responses are the
Product model from db/model.py.
"""

import math
import re

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db import db_queries
from app.db.model import Category, Money, Page, Product, ProductImage, ProductStatus
from app.routes.deps import owner_id, require_permission

router = APIRouter(tags=["Products"])


async def _get_or_404(product_id: str, created_by: str | None = None) -> Product:
    product = await db_queries.get_by_id(product_id, created_by)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


async def _get_category_or_400(category_id: str) -> Category:
    """The category a product points to must exist and be top-level."""
    category = await db_queries.get_category(category_id)
    if category is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Category not found")
    if category.parent_id is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "category_id must be a top-level category")
    return category


async def _get_subcategory_or_400(subcategory_id: str, category_id: str) -> Category:
    """The subcategory must exist and belong to the product's category."""
    subcategory = await db_queries.get_category(subcategory_id)
    if subcategory is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Subcategory not found")
    if subcategory.parent_id != category_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Subcategory does not belong to this category")
    return subcategory


def sku_prefix(category_name: str) -> str:
    """First 3 letters of the category name in capitals: "Electronics" -> "ELE".

    Public (no underscore) because scripts/seed_products.py uses it too.
    """
    letters = re.sub(r"[^A-Za-z]", "", category_name)
    return letters[:3].upper() or "PRD"


# ---------- create ----------
class ProductCreate(BaseModel):
    """Body of POST /products. sku, status and created_by are set by the server."""

    # Trim spaces around text fields before validating them.
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_id: str = Field(min_length=1, description="Id from GET /products/categories")
    subcategory_id: str | None = Field(
        default=None, min_length=1, description="Id from GET /products/categories?parent_id=<category_id>"
    )
    brand: str | None = Field(default=None, max_length=100)
    supplier_ids: list[str] = []
    cost_price: Money
    selling_price: Money
    reorder_level: int = Field(default=0, ge=0)
    tax_percentage: float = Field(default=0, ge=0, le=100)
    unit: str = Field(default="pcs", min_length=1, max_length=20)
    images: list[ProductImage] = []

    @model_validator(mode="after")
    def selling_not_below_cost(self):
        if self.selling_price < self.cost_price:
            raise ValueError("selling_price cannot be lower than cost_price")
        return self


@router.post("", response_model=Product, status_code=status.HTTP_201_CREATED)
async def create_product(data: ProductCreate, user: dict = Depends(require_permission("product:create"))):
    category = await _get_category_or_400(data.category_id)
    subcategory = None
    if data.subcategory_id is not None:
        subcategory = await _get_subcategory_or_400(data.subcategory_id, category.id)

    # The SKU always comes from the top-level category.
    prefix = sku_prefix(category.name)
    number = await db_queries.next_sequence(prefix)
    sku = f"{prefix}-{number:06d}"  # e.g. ELE-000001

    product = Product(
        **data.model_dump(),
        sku=sku,
        # Copy of the category name so product lists don't need a second lookup.
        category_name=category.name,
        subcategory_name=subcategory.name if subcategory else None,
        created_by=user["id"],
        updated_by=user["id"],
    )
    try:
        return await db_queries.create(product)
    except db_queries.DuplicateSkuError:
        # Only possible if the counter was reset by hand.
        raise HTTPException(status.HTTP_409_CONFLICT, f"SKU {sku} already exists, try again")


# ---------- list ----------
@router.get("", response_model=Page[Product], dependencies=[Depends(require_permission("product:read"))])
async def list_products(
    search: str | None = Query(None, max_length=100, description="Part of the name or SKU"),
    category_id: str | None = None,
    subcategory_id: str | None = None,
    status: ProductStatus | None = None,
    supplier_id: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    filters = {
        "search": search,
        "category_id": category_id,
        "subcategory_id": subcategory_id,
        "status": status,
        "supplier_id": supplier_id,
    }
    skip = (page - 1) * page_size
    products = await db_queries.list_products(skip=skip, limit=page_size, **filters)
    total = await db_queries.count(**filters)
    return {
        "items": products,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": math.ceil(total / page_size),
    }


# ---------- get ----------
@router.get("/{product_id}", response_model=Product, dependencies=[Depends(require_permission("product:read"))])
async def get_product(product_id: str):
    return await _get_or_404(product_id)


# ---------- update ----------
class ProductUpdate(BaseModel):
    """Body of PATCH /products/{id}. Every field is optional: only the fields sent are changed.

    sku, status and created_by can't be changed here.
    Send "subcategory_id": null to remove the product's subcategory.
    """

    # Trim spaces around text fields before validating them.
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_id: str | None = Field(default=None, min_length=1)
    subcategory_id: str | None = Field(default=None, min_length=1)
    brand: str | None = Field(default=None, max_length=100)
    supplier_ids: list[str] | None = None
    cost_price: Money | None = None
    selling_price: Money | None = None
    reorder_level: int | None = Field(default=None, ge=0)
    tax_percentage: float | None = Field(default=None, ge=0, le=100)
    unit: str | None = Field(default=None, min_length=1, max_length=20)
    images: list[ProductImage] | None = None


@router.patch("/{product_id}", response_model=Product)
async def update_product(
    product_id: str, data: ProductUpdate, user: dict = Depends(require_permission("product:update"))
):
    # Only the fields the client actually sent.
    fields = data.model_dump(exclude_unset=True, exclude_none=True)
    # "subcategory_id": null is the one null we act on: it removes the subcategory.
    remove_subcategory = "subcategory_id" in data.model_fields_set and data.subcategory_id is None
    if not fields and not remove_subcategory:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No fields to update")

    # Prices are checked against the stored values for anything not sent.
    # A supplier can only update their own product; anyone else's is "not found".
    current = await _get_or_404(product_id, owner_id(user))
    cost = fields.get("cost_price", current.cost_price)
    selling = fields.get("selling_price", current.selling_price)
    if selling < cost:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "selling_price cannot be lower than cost_price")

    # Moving to another category: it must exist and be top-level. The SKU stays the same.
    category_id = current.category_id
    if "category_id" in fields:
        category = await _get_category_or_400(fields["category_id"])
        category_id = category.id
        fields["category_id"] = category.id
        fields["category_name"] = category.name

    if "subcategory_id" in fields:
        # New subcategory: it must belong to the (new or current) category.
        subcategory = await _get_subcategory_or_400(fields["subcategory_id"], category_id)
        fields["subcategory_id"] = subcategory.id
        fields["subcategory_name"] = subcategory.name
    elif remove_subcategory:
        fields["subcategory_id"] = None
        fields["subcategory_name"] = None
    elif category_id != current.category_id and current.subcategory_id is not None:
        # The old subcategory belongs to the old category, so the client must choose.
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Product has a subcategory: send subcategory_id for the new category, or null to remove it",
        )

    # Current product + the changes, validated again as a Product.
    updated = Product.model_validate({**current.model_dump(), **fields, "updated_by": user["id"]})
    product = await db_queries.update(updated)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


# ---------- delete ----------
@router.delete("/{product_id}", response_model=Product)
async def delete_product(product_id: str, user: dict = Depends(require_permission("product:delete"))):
    """Soft delete: the product is marked inactive but stays in the database.

    A supplier can only delete their own product; anyone else's is "not found".
    """
    current = await _get_or_404(product_id, owner_id(user))
    updated = current.model_copy(update={"status": ProductStatus.INACTIVE, "updated_by": user["id"]})
    product = await db_queries.update(updated)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product
