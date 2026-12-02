"""/products/categories endpoints: create, list, get and delete. Categories can't be renamed.

Two levels: a top-level category (no parent_id) and its subcategories (parent_id = the category's id).
Both live in the same collection and use the same endpoints.

Each request model sits right above the route that uses it. Responses are the
Category model from db/model.py.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.db import db_queries
from app.db.model import Category
from app.routes.deps import require_permission

router = APIRouter(tags=["Categories"])


# ---------- create ----------
class CategoryCreate(BaseModel):
    """Body of POST /products/categories. Send parent_id to create a subcategory."""

    # Trim spaces first: " Electronics " is the same as "Electronics", and "   " is too short.
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100)
    parent_id: str | None = Field(default=None, min_length=1, description="Top-level category id, for a subcategory")


@router.post("", response_model=Category, status_code=status.HTTP_201_CREATED)
async def create_category(data: CategoryCreate, user: dict = Depends(require_permission("product:create"))):
    if data.parent_id is not None:
        parent = await db_queries.get_category(data.parent_id)
        if parent is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Parent category not found")
        # Only 2 levels: a subcategory can't have its own subcategories.
        if parent.parent_id is not None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Subcategories can only be added under a top-level category"
            )

    category = Category(name=data.name, parent_id=data.parent_id, created_by=user["id"])
    try:
        return await db_queries.create_category(category)
    except db_queries.DuplicateCategoryError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Category '{data.name}' already exists here")


# ---------- list ----------
@router.get("", response_model=list[Category], dependencies=[Depends(require_permission("product:read"))])
async def list_categories(
    parent_id: str | None = Query(None, description="Leave empty for top-level categories"),
):
    return await db_queries.list_categories(parent_id)


# ---------- get ----------
@router.get("/{category_id}", response_model=Category, dependencies=[Depends(require_permission("product:read"))])
async def get_category(category_id: str):
    category = await db_queries.get_category(category_id)
    if category is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Category not found")
    return category


# ---------- delete ----------
@router.delete(
    "/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_permission("product:delete"))],
)
async def delete_category(category_id: str):
    """Hard delete: only if the category has no subcategories and no product uses it."""
    if await db_queries.get_category(category_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Category not found")

    subcategories = await db_queries.count_subcategories(category_id)
    if subcategories:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Category has {subcategories} subcategory(ies)")

    in_use = await db_queries.count_products_in_category(category_id)
    if in_use:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Category is used by {in_use} product(s)")

    if not await db_queries.delete_category(category_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Category not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
