"""What we store in MongoDB, one model per collection.

The same models are also what the API returns (used as response_model), so a
field that isn't here can never reach the client.
"""

from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Generic, TypeVar

from bson import Decimal128, ObjectId
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _to_str(value):
    """Mongo's ObjectId -> plain string."""
    if isinstance(value, ObjectId):
        return str(value)
    return value


def _to_decimal(value):
    """Mongo's Decimal128 -> Python Decimal."""
    if isinstance(value, Decimal128):
        return value.to_decimal()
    return value


# An id that is an ObjectId in MongoDB but a string in Python and in the API.
PyObjectId = Annotated[str, BeforeValidator(_to_str)]

# Money is a Decimal, not a float: floats round (0.1 + 0.2 = 0.30000000000000004).
Money = Annotated[Decimal, BeforeValidator(_to_decimal), Field(ge=0, decimal_places=2)]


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
    """One page of results, e.g. Page[Order]. Used by list endpoints."""

    items: list[T]
    total: int  # matches across all pages
    page: int
    page_size: int
    pages: int


# ---------- Payment ----------
class PaymentMethod(StrEnum):
    UPI = "upi"
    CARD = "card"
    NETBANKING = "netbanking"
    CASH = "cash"


class PaymentStatus(StrEnum):
    SUCCESS = "success"
    REFUNDED = "refunded"


class Payment(MongoModel):
    """A mock payment: there is no real gateway, so a new payment is always successful."""

    amount: Money
    method: PaymentMethod
    status: PaymentStatus = PaymentStatus.SUCCESS
    order_id: PyObjectId | None = None  # set when an order uses this payment
    created_by: str
    created_at: datetime = Field(default_factory=utcnow)

    def to_mongo(self) -> dict:
        data = super().to_mongo()
        # BSON can't store Python Decimal; use Decimal128.
        data["amount"] = Decimal128(str(self.amount))
        if self.order_id is not None:
            data["order_id"] = ObjectId(self.order_id)
        return data


# ---------- Order ----------
class OrderStatus(StrEnum):
    PLACED = "placed"
    CANCELLED = "cancelled"


class OrderItem(BaseModel):
    """One line of an order. sku, name and unit_price are copied from product-service
    when the order is placed, so a later price change doesn't touch old orders."""

    product_id: PyObjectId
    sku: str
    name: str
    unit_price: Money
    quantity: int
    line_total: Money  # unit_price x quantity


class Recipient(BaseModel):
    """Who receives the order."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(pattern=r"^\d{10,15}$", description="Digits only, e.g. 9876543210")
    email: str | None = Field(default=None, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class Address(BaseModel):
    """Where the order is delivered."""

    model_config = ConfigDict(str_strip_whitespace=True)

    line1: str = Field(min_length=2, max_length=200)
    line2: str | None = Field(default=None, max_length=200)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    pincode: str = Field(pattern=r"^\d{6}$", description="6 digits, e.g. 110020")
    country: str = Field(default="India", min_length=2, max_length=100)


class Order(MongoModel):
    order_number: str  # e.g. "ORD-000001"
    items: list[OrderItem]
    total_amount: Money
    recipient: Recipient
    delivery_address: Address
    warehouse_id: PyObjectId  # the stock is taken out of this warehouse
    payment_id: PyObjectId  # the payment that paid for this order
    status: OrderStatus = OrderStatus.PLACED
    notes: str | None = None
    created_by: str  # the customer who placed the order
    supplier_id: str | None = None  # owner of the warehouse, so the supplier can see the order
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    def to_mongo(self) -> dict:
        data = super().to_mongo()
        data["total_amount"] = Decimal128(str(self.total_amount))
        data["warehouse_id"] = ObjectId(self.warehouse_id)
        data["payment_id"] = ObjectId(self.payment_id)
        for item, stored in zip(self.items, data["items"]):
            stored["product_id"] = ObjectId(item.product_id)
            stored["unit_price"] = Decimal128(str(item.unit_price))
            stored["line_total"] = Decimal128(str(item.line_total))
        return data
