"""All MongoDB access for suppliers. No other file talks to this collection.

Functions take and return the models from db/model.py, never raw Mongo dicts.
"""

import re

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.database import get_db
from app.db.model import Supplier, utcnow


class DuplicateSupplierError(Exception):
    """Raised when a supplier with the same name (any case) already exists."""


def _suppliers():
    return get_db()["suppliers"]


def _to_object_id(value: str) -> ObjectId | None:
    """Turn a string id into an ObjectId, or None if it isn't a valid id."""
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


async def create_indexes() -> None:
    # MongoDB itself refuses a second supplier with the same name.
    await _suppliers().create_index("name_lower", unique=True)
    # For the list: filter by status, sorted A to Z.
    await _suppliers().create_index([("status", 1), ("name_lower", 1)])


async def create_supplier(supplier: Supplier) -> Supplier:
    try:
        result = await _suppliers().insert_one(supplier.to_mongo())
    except DuplicateKeyError:
        raise DuplicateSupplierError(supplier.name)
    return supplier.model_copy(update={"id": str(result.inserted_id)})


async def get_supplier(supplier_id: str) -> Supplier | None:
    oid = _to_object_id(supplier_id)
    if oid is None:
        return None
    doc = await _suppliers().find_one({"_id": oid})
    return Supplier.model_validate(doc) if doc else None


def _filters(search=None, status=None) -> dict:
    """Optional filters, all applied by MongoDB."""
    query = {}
    if search:
        # Case-insensitive "contains" on the name or the contact person.
        # re.escape: a search like "a.b" is taken literally, not as a pattern.
        pattern = {"$regex": re.escape(search), "$options": "i"}
        query["$or"] = [{"name": pattern}, {"contact_person": pattern}]
    if status:
        query["status"] = status
    return query


async def list_suppliers(skip: int, limit: int, **filters) -> list[Supplier]:
    """A to Z."""
    cursor = _suppliers().find(_filters(**filters)).sort("name_lower", 1).skip(skip).limit(limit)
    return [Supplier.model_validate(doc) for doc in await cursor.to_list()]


async def count_suppliers(**filters) -> int:
    return await _suppliers().count_documents(_filters(**filters))


async def update_supplier(supplier_id: str, fields: dict, user_id: str) -> Supplier | None:
    """Change only the given fields, in one atomic query. Return None if the supplier doesn't exist."""
    oid = _to_object_id(supplier_id)
    if oid is None:
        return None
    if "name" in fields:
        fields["name_lower"] = fields["name"].lower()
    fields.update(updated_by=user_id, updated_at=utcnow())
    try:
        doc = await _suppliers().find_one_and_update(
            {"_id": oid}, {"$set": fields}, return_document=ReturnDocument.AFTER
        )
    except DuplicateKeyError:
        raise DuplicateSupplierError(fields["name"])
    return Supplier.model_validate(doc) if doc else None
