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
    """Raised when the name (any case) is taken, or the user already has a profile.

    `field` says which: "name" or "user_id".
    """

    def __init__(self, field: str):
        super().__init__(field)
        self.field = field


def _duplicate_field(error: DuplicateKeyError) -> str:
    """Which unique index refused the write: "user_id" or "name"."""
    key = (error.details or {}).get("keyPattern", {})
    return "user_id" if "user_id" in key else "name"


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
    # One profile per supplier user.
    await _suppliers().create_index("user_id", unique=True)
    # For the list: filter by status, sorted A to Z.
    await _suppliers().create_index([("status", 1), ("name_lower", 1)])


def _query(supplier_id: str, user_id: str | None) -> dict | None:
    """Match the profile by id; with user_id, only if it belongs to that user. None if the id is invalid."""
    oid = _to_object_id(supplier_id)
    if oid is None:
        return None
    query = {"_id": oid}
    if user_id:
        query["user_id"] = user_id  # suppliers only find their own profile
    return query


async def save_profile(user_id: str, fields: dict) -> Supplier:
    """Create or replace this supplier user's profile, in one atomic query.

    The first save creates it (user_id, status, created_by and created_at are set only then);
    later saves update the same profile.
    """
    now = utcnow()
    update = {
        "$set": {**fields, "name_lower": fields["name"].lower(), "updated_by": user_id, "updated_at": now},
        "$setOnInsert": {"status": "active", "created_by": user_id, "created_at": now},
    }
    try:
        doc = await _suppliers().find_one_and_update(
            {"user_id": user_id}, update, upsert=True, return_document=ReturnDocument.AFTER
        )
    except DuplicateKeyError as error:
        raise DuplicateSupplierError(_duplicate_field(error))
    return Supplier.model_validate(doc)


async def get_by_user(user_id: str) -> Supplier | None:
    """The profile that belongs to this supplier user, or None."""
    doc = await _suppliers().find_one({"user_id": user_id})
    return Supplier.model_validate(doc) if doc else None


async def get_supplier(supplier_id: str) -> Supplier | None:
    query = _query(supplier_id, None)
    if query is None:
        return None
    doc = await _suppliers().find_one(query)
    return Supplier.model_validate(doc) if doc else None


def _filters(search=None, status=None, user_id=None) -> dict:
    """Optional filters, all applied by MongoDB."""
    query = {}
    if user_id:
        query["user_id"] = user_id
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


async def update_supplier(supplier_id: str, fields: dict, user_id: str, owner_id: str | None) -> Supplier | None:
    """Change only the given fields, in one atomic query.

    With owner_id, only that user's profile can change. Return None if no such profile.
    """
    query = _query(supplier_id, owner_id)
    if query is None:
        return None
    if "name" in fields:
        fields["name_lower"] = fields["name"].lower()
    fields.update(updated_by=user_id, updated_at=utcnow())
    try:
        doc = await _suppliers().find_one_and_update(query, {"$set": fields}, return_document=ReturnDocument.AFTER)
    except DuplicateKeyError as error:
        raise DuplicateSupplierError(_duplicate_field(error))
    return Supplier.model_validate(doc) if doc else None


async def delete_supplier(supplier_id: str, owner_id: str | None) -> bool:
    """Remove the profile for good. With owner_id, only that user's profile. True if one was deleted."""
    query = _query(supplier_id, owner_id)
    if query is None:
        return False
    result = await _suppliers().delete_one(query)
    return result.deleted_count == 1
