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
    # use_enum_values: enums (like status) are stored as plain strings.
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
    """One page of results, e.g. Page[Supplier]. Used by list endpoints."""

    items: list[T]
    total: int  # matches across all pages
    page: int
    page_size: int
    pages: int


class Address(BaseModel):
    """A postal address (same fields as the delivery address in order-service)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    line1: str = Field(min_length=2, max_length=200)
    line2: str | None = Field(default=None, max_length=200)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    pincode: str = Field(pattern=r"^\d{6}$", description="6 digits, e.g. 110020")
    country: str = Field(default="India", min_length=2, max_length=100)


# ---------- Supplier ----------
class SupplierStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"  # hidden for now; DELETE /suppliers/{id} removes a profile for good


class Supplier(MongoModel):
    """A supplier's business profile. Each supplier user has at most one."""

    user_id: str  # the supplier user who owns this profile (from their token)
    name: str
    contact_person: str
    phone: str
    email: str
    address: Address
    gst_number: str | None = None  # e.g. 07AAACA1234A1Z5
    payment_terms: str | None = None  # e.g. "Net 30"
    status: SupplierStatus = SupplierStatus.ACTIVE
    created_by: str
    updated_by: str
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    def to_mongo(self) -> dict:
        data = super().to_mongo()
        # Stored only for the unique index: "Acme" and "acme" are the same supplier.
        data["name_lower"] = self.name.lower()
        return data
