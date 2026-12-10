"""All MongoDB access for warehouses, stock and movements. No other file talks to these collections.

Functions take and return the models from db/model.py, never raw Mongo dicts.
"""

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.database import get_db
from app.db.model import Movement, Stock, Warehouse, utcnow


class DuplicateWarehouseError(Exception):
    """Raised when a warehouse with the same name (any case) already exists."""


def _warehouses():
    return get_db()["warehouses"]


def _stock():
    # One document per (product, warehouse) pair.
    return get_db()["stock"]


def _movements():
    # The stock history: one document per stock-in or stock-out.
    return get_db()["movements"]


def _to_object_id(value: str) -> ObjectId | None:
    """Turn a string id into an ObjectId, or None if it isn't a valid id."""
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


async def create_indexes() -> None:
    await _warehouses().create_index("name_lower", unique=True)
    # One stock document per product per warehouse.
    await _stock().create_index([("product_id", 1), ("warehouse_id", 1)], unique=True)
    await _stock().create_index("warehouse_id")
    await _movements().create_index([("product_id", 1), ("created_at", -1)])
    await _movements().create_index([("warehouse_id", 1), ("created_at", -1)])


# ---------- warehouses ----------


async def create_warehouse(warehouse: Warehouse) -> Warehouse:
    try:
        result = await _warehouses().insert_one(warehouse.to_mongo())
    except DuplicateKeyError:
        raise DuplicateWarehouseError(warehouse.name)
    return warehouse.model_copy(update={"id": str(result.inserted_id)})


async def list_warehouses() -> list[Warehouse]:
    """All warehouses, A to Z."""
    docs = await _warehouses().find().sort("name_lower", 1).to_list()
    return [Warehouse.model_validate(doc) for doc in docs]


async def get_warehouse(warehouse_id: str, created_by: str | None = None) -> Warehouse | None:
    """Find a warehouse. With created_by, only that user's warehouse is found."""
    oid = _to_object_id(warehouse_id)
    if oid is None:
        return None
    query = {"_id": oid}
    if created_by:
        query["created_by"] = created_by  # suppliers only find their own warehouses
    doc = await _warehouses().find_one(query)
    return Warehouse.model_validate(doc) if doc else None


async def get_warehouse_by_name(name: str) -> Warehouse | None:
    """Name match in any case ("delhi" finds "Delhi"). Used by the seed script."""
    doc = await _warehouses().find_one({"name_lower": name.lower()})
    return Warehouse.model_validate(doc) if doc else None


async def count_stock_in_warehouse(warehouse_id: str) -> int:
    """How many products still have quantity above 0 in this warehouse."""
    return await _stock().count_documents({"warehouse_id": _to_object_id(warehouse_id), "quantity": {"$gt": 0}})


async def delete_warehouse(warehouse_id: str) -> bool:
    """Remove the warehouse for good. Return True if something was deleted."""
    oid = _to_object_id(warehouse_id)
    if oid is None:
        return False
    result = await _warehouses().delete_one({"_id": oid})
    return result.deleted_count == 1


# ---------- stock ----------


async def stock_in(product_id: str, warehouse_id: str, quantity: int) -> Stock:
    """Add `quantity`. The first time a product enters a warehouse, its stock document is created."""
    query = {"product_id": ObjectId(product_id), "warehouse_id": ObjectId(warehouse_id)}
    update = {"$inc": {"quantity": quantity}, "$set": {"updated_at": utcnow()}}
    try:
        doc = await _stock().find_one_and_update(query, update, upsert=True, return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        # Two first-time stock-ins at the same moment: the other one created the document, so add again.
        doc = await _stock().find_one_and_update(query, update, return_document=ReturnDocument.AFTER)
    return Stock.model_validate(doc)


async def stock_out(product_id: str, warehouse_id: str, quantity: int) -> Stock | None:
    """Remove `quantity`, only if there is enough. Return None if there isn't.

    The "quantity >= ..." check and the $inc happen in one atomic step, so stock never goes below 0,
    even when two requests arrive at the same moment.
    """
    doc = await _stock().find_one_and_update(
        {"product_id": ObjectId(product_id), "warehouse_id": ObjectId(warehouse_id), "quantity": {"$gte": quantity}},
        {"$inc": {"quantity": -quantity}, "$set": {"updated_at": utcnow()}},
        return_document=ReturnDocument.AFTER,
    )
    return Stock.model_validate(doc) if doc else None


async def stock_levels(warehouse_id: str, product_ids: list[str]) -> dict[str, int]:
    """Quantity of each product in this warehouse, in one query: {product_id: quantity}.

    A product with no stock document (or an invalid id) is left out, so its quantity is 0.
    """
    oids = [oid for oid in map(_to_object_id, product_ids) if oid is not None]
    cursor = _stock().find({"warehouse_id": ObjectId(warehouse_id), "product_id": {"$in": oids}})
    return {str(doc["product_id"]): doc["quantity"] for doc in await cursor.to_list()}


def _filters(product_id=None, warehouse_id=None) -> dict:
    """Optional filters. An invalid id stays a string and matches nothing."""
    query = {}
    if product_id:
        query["product_id"] = _to_object_id(product_id) or product_id
    if warehouse_id:
        query["warehouse_id"] = _to_object_id(warehouse_id) or warehouse_id
    return query


async def list_stock(skip: int, limit: int, **filters) -> list[Stock]:
    cursor = _stock().find(_filters(**filters)).sort("updated_at", -1).skip(skip).limit(limit)
    return [Stock.model_validate(doc) for doc in await cursor.to_list()]


async def count_stock(**filters) -> int:
    return await _stock().count_documents(_filters(**filters))


# ---------- movements (history) ----------


async def add_movement(movement: Movement) -> Movement:
    result = await _movements().insert_one(movement.to_mongo())
    return movement.model_copy(update={"id": str(result.inserted_id)})


async def list_movements(skip: int, limit: int, **filters) -> list[Movement]:
    """Newest first."""
    cursor = _movements().find(_filters(**filters)).sort("created_at", -1).skip(skip).limit(limit)
    return [Movement.model_validate(doc) for doc in await cursor.to_list()]


async def count_movements(**filters) -> int:
    return await _movements().count_documents(_filters(**filters))
