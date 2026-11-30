"""What we store in MongoDB, one model per collection.

The same models are also what the API returns (used as response_model), so a
field that isn't here can never reach the client.
"""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Generic, TypeVar

from bson import ObjectId
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _to_str(value):
    """Mongo's ObjectId -> plain string."""
    if isinstance(value, ObjectId):
        return str(value)
    return value


# An id that is an ObjectId in MongoDB but a string in Python and in the API.
PyObjectId = Annotated[str, BeforeValidator(_to_str)]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MongoModel(BaseModel):
    """Base class: reads Mongo's `_id` into `id`, and turns the model back into a Mongo dict."""

    # populate_by_name: the model can be filled with "id" as well as "_id".
    # use_enum_values: enums (like the movement type) are stored as plain strings.
    model_config = ConfigDict(populate_by_name=True, use_enum_values=True)

    # validation_alias: read from "_id" in MongoDB, but shown as "id" in the API.
    id: PyObjectId | None = Field(default=None, validation_alias="_id")

    def to_mongo(self) -> dict:
        """Dict ready for insert_one(). Without an id, MongoDB generates one."""
        data = self.model_dump(exclude={"id"})
        if self.id is not None:
            data["_id"] = ObjectId(self.id)
        return data


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """One page of results, e.g. Page[Stock]. Used by list endpoints."""

    items: list[T]
    total: int  # matches across all pages
    page: int
    page_size: int
    pages: int


# ---------- Warehouse ----------
class Warehouse(MongoModel):
    name: str
    location: str
    created_by: str
    created_at: datetime = Field(default_factory=utcnow)

    def to_mongo(self) -> dict:
        data = super().to_mongo()
        # Stored only for the unique index: "Delhi" and "delhi" are the same warehouse.
        data["name_lower"] = self.name.lower()
        return data


# ---------- Stock ----------
class Stock(MongoModel):
    """How many of one product are in one warehouse.

    Only read through this model: the quantity is changed with $inc in db_queries.
    """

    product_id: PyObjectId  # id from product-service
    warehouse_id: PyObjectId  # reference to Warehouse.id
    quantity: int = 0
    updated_at: datetime = Field(default_factory=utcnow)


# ---------- Movement ----------
class MovementType(StrEnum):
    IN = "in"
    OUT = "out"


class Movement(MongoModel):
    """One line in the stock history. Written once, never changed."""

    product_id: PyObjectId
    warehouse_id: PyObjectId
    type: MovementType
    quantity: int  # always positive; `type` says if it was added or removed
    quantity_after: int  # stock left in the warehouse after this movement
    remarks: str | None = None
    performed_by: str
    created_at: datetime = Field(default_factory=utcnow)

    def to_mongo(self) -> dict:
        data = super().to_mongo()
        data["product_id"] = ObjectId(self.product_id)
        data["warehouse_id"] = ObjectId(self.warehouse_id)
        return data
