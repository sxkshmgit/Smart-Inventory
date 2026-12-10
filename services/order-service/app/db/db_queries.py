"""All MongoDB access for payments and orders. No other file talks to these collections.

Functions take and return the models from db/model.py, never raw Mongo dicts.
"""

from decimal import Decimal

from bson import ObjectId
from bson.decimal128 import Decimal128
from bson.errors import InvalidId
from pymongo import ReturnDocument

from app.core.database import get_db
from app.db.model import Order, OrderStatus, Payment, PaymentStatus, utcnow


def _counters():
    # One document per counter, e.g. {"_id": "ORD", "value": 42}.
    return get_db()["counters"]


def _payments():
    return get_db()["payments"]


def _orders():
    return get_db()["orders"]


def _to_object_id(value: str) -> ObjectId | None:
    """Turn a string id into an ObjectId, or None if it isn't a valid id."""
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


async def create_indexes() -> None:
    db = get_db()
    # Create the payments collection on startup, so it is visible before the first payment.
    if "payments" not in await db.list_collection_names():
        await db.create_collection("payments")

    await _orders().create_index("order_number", unique=True)
    # One payment can pay for only one order.
    await _orders().create_index("payment_id", unique=True)
    await _orders().create_index([("status", 1), ("created_at", -1)])
    await _orders().create_index("warehouse_id")


async def next_order_number() -> str:
    """Return the next order number: ORD-000001, ORD-000002...

    $inc is atomic, so two orders at the same moment never get the same number.
    """
    counter = await _counters().find_one_and_update(
        {"_id": "ORD"},
        {"$inc": {"value": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return f"ORD-{counter['value']:06d}"


def new_order_id() -> str:
    """An id for an order that isn't saved yet, so its payment can point to it first."""
    return str(ObjectId())


# ---------- payments ----------


async def create_payment(payment: Payment) -> Payment:
    result = await _payments().insert_one(payment.to_mongo())
    return payment.model_copy(update={"id": str(result.inserted_id)})


async def get_payment(payment_id: str, created_by: str | None = None) -> Payment | None:
    """Find a payment. With created_by, only that user's payment is found."""
    oid = _to_object_id(payment_id)
    if oid is None:
        return None
    query = {"_id": oid}
    if created_by:
        query["created_by"] = created_by
    doc = await _payments().find_one(query)
    return Payment.model_validate(doc) if doc else None


async def claim_payment(payment_id: str, order_id: str, amount: Decimal) -> Payment | None:
    """Mark the payment as used by this order. Return None if it can't be used.

    MongoDB checks everything in one atomic step: the payment exists, is successful, is unused
    and its amount equals the order total. So the same payment can never be used for two orders,
    even when both arrive at the same moment.
    """
    oid = _to_object_id(payment_id)
    if oid is None:
        return None
    doc = await _payments().find_one_and_update(
        {"_id": oid, "status": PaymentStatus.SUCCESS, "order_id": None, "amount": Decimal128(amount)},
        {"$set": {"order_id": ObjectId(order_id)}},
        return_document=ReturnDocument.AFTER,
    )
    return Payment.model_validate(doc) if doc else None


async def payment_error(payment_id: str, amount: Decimal) -> str:
    """Why claim_payment failed. MongoDB checks the payment and builds the message in one aggregate query."""
    oid = _to_object_id(payment_id)
    if oid is None:
        return "Payment not found"
    cursor = await _payments().aggregate([
        # 1. Find the payment by its id.
        {"$match": {"_id": oid}},
        # 2. Check it in order and return only the message.
        {"$project": {"_id": 0, "message": {"$switch": {
            "branches": [
                {"case": {"$ne": ["$status", PaymentStatus.SUCCESS]}, "then": "Payment is not successful"},
                {"case": {"$ne": ["$order_id", None]}, "then": "Payment already used for another order"},
                {"case": {"$ne": ["$amount", Decimal128(amount)]}, "then": {"$concat": [
                    "Payment amount ", {"$toString": "$amount"}, " does not match order total ", str(amount),
                ]}},
            ],
            # Passed every check: another order claimed it a moment ago.
            "default": "Payment already used for another order",
        }}}},
    ])
    docs = await cursor.to_list()
    return docs[0]["message"] if docs else "Payment not found"


async def release_payment(payment_id: str, order_id: str) -> None:
    """Undo claim_payment when the order could not be placed, so the payment can be used again."""
    await _payments().update_one(
        {"_id": ObjectId(payment_id), "order_id": ObjectId(order_id)},
        {"$set": {"order_id": None}},
    )


async def refund_payment(payment_id: str) -> None:
    """Mark the payment as refunded (used when its order is cancelled)."""
    await _payments().update_one({"_id": ObjectId(payment_id)}, {"$set": {"status": PaymentStatus.REFUNDED}})


# ---------- orders ----------


async def create_order(order: Order) -> Order:
    await _orders().insert_one(order.to_mongo())
    return order


async def get_order(order_id: str, scope: dict | None = None) -> Order | None:
    """Find an order. scope limits it to the user's own orders, e.g. {"created_by": id}."""
    oid = _to_object_id(order_id)
    if oid is None:
        return None
    doc = await _orders().find_one({"_id": oid, **(scope or {})})
    return Order.model_validate(doc) if doc else None


def _filters(status=None, warehouse_id=None, scope=None) -> dict:
    """Optional filters, plus the user's scope. An invalid id stays a string and matches nothing."""
    query = dict(scope or {})
    if status:
        query["status"] = status
    if warehouse_id:
        query["warehouse_id"] = _to_object_id(warehouse_id) or warehouse_id
    return query


async def list_orders(skip: int, limit: int, **filters) -> list[Order]:
    """Newest first."""
    cursor = _orders().find(_filters(**filters)).sort("created_at", -1).skip(skip).limit(limit)
    return [Order.model_validate(doc) for doc in await cursor.to_list()]


async def count_orders(**filters) -> int:
    return await _orders().count_documents(_filters(**filters))


async def cancel_order(order_id: str) -> Order | None:
    """placed -> cancelled. Return None if the order doesn't exist or isn't placed.

    The status check and the change happen in one atomic step, so an order can be cancelled
    (and its stock put back) only once.
    """
    oid = _to_object_id(order_id)
    if oid is None:
        return None
    doc = await _orders().find_one_and_update(
        {"_id": oid, "status": OrderStatus.PLACED},
        {"$set": {"status": OrderStatus.CANCELLED, "updated_at": utcnow()}},
        return_document=ReturnDocument.AFTER,
    )
    return Order.model_validate(doc) if doc else None
