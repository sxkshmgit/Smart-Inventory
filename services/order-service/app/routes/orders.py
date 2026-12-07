"""Order endpoints: preview the total, place an order, list and get orders.

Flow: POST /orders/preview (check stock, get the total) -> POST /payments (pay it) -> POST /orders (with the payment_id).
The preview checks stock first, so nobody pays for items that are out of stock.
An order is placed only if its payment is successful, unused and matches the total.
"""

import math
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import inventory_client
from app.db import db_queries
from app.db.model import Address, Money, Order, OrderItem, OrderStatus, Page, PaymentStatus, Recipient
from app.inventory_client import NotEnoughStock
from app.product_client import get_active_product
from app.routes.deps import require_permission

router = APIRouter(tags=["Orders"])


# ---------- request and response bodies ----------
class OrderItemIn(BaseModel):
    """One line of an order, as the client sends it. Name and price come from product-service."""

    product_id: str = Field(min_length=1, description="Id from GET /products")
    quantity: int = Field(ge=1, le=1_000_000)


class PreviewRequest(BaseModel):
    """Body of POST /orders/preview."""

    model_config = ConfigDict(str_strip_whitespace=True)

    items: list[OrderItemIn] = Field(min_length=1, max_length=50)
    warehouse_id: str = Field(min_length=1, description="Id from GET /inventory/warehouses")

    @model_validator(mode="after")
    def no_duplicate_products(self):
        product_ids = [item.product_id for item in self.items]
        if len(product_ids) != len(set(product_ids)):
            raise ValueError("Each product can appear only once; increase its quantity instead")
        return self


class OrderCreate(PreviewRequest):
    """Body of POST /orders: the preview body (items, warehouse) plus the payment and who receives it."""

    payment_id: str = Field(min_length=1, description="Id from POST /payments")
    recipient: Recipient
    delivery_address: Address
    notes: str | None = Field(default=None, max_length=500)


class OrderPreview(BaseModel):
    """Response of POST /orders/preview: pay total_amount, then place the order."""

    items: list[OrderItem]
    total_amount: Money


# ---------- helpers ----------
async def _build_items(items: list[OrderItemIn], token: str) -> list[OrderItem]:
    """Look up each product and copy its sku, name and current price into the order line."""
    lines = []
    for item in items:
        product = await get_active_product(item.product_id, token)
        if product is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Product {item.product_id} not found or inactive")
        unit_price = Decimal(product["selling_price"])
        lines.append(
            OrderItem(
                product_id=item.product_id,
                sku=product["sku"],
                name=product["name"],
                unit_price=unit_price,
                quantity=item.quantity,
                line_total=unit_price * item.quantity,
            )
        )
    return lines


def _total(lines: list[OrderItem]) -> Decimal:
    return sum((line.line_total for line in lines), Decimal("0.00"))


async def _check_stock(lines: list[OrderItem], warehouse_id: str, token: str) -> None:
    """One call to inventory-service checks the stock of all lines. 409 if any is short."""
    items = [{"product_id": line.product_id, "quantity": line.quantity} for line in lines]
    shortages = await inventory_client.check_stock(warehouse_id, items, token)
    if shortages:
        short = shortages[0]
        sku = next(line.sku for line in lines if line.product_id == short["product_id"])
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Not enough stock for {sku} (available {short['available']}, requested {short['requested']})",
        )


async def _check_payment(payment_id: str, total: Decimal) -> None:
    """The payment must exist, be successful, be unused, and match the order total."""
    payment = await db_queries.get_payment(payment_id)
    if payment is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment not found")
    if payment.status != PaymentStatus.SUCCESS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment is not successful")
    if payment.order_id is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment already used for another order")
    if payment.amount != total:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Payment amount {payment.amount} does not match order total {total}"
        )


async def _take_stock(lines, warehouse_id, order_number, token) -> None:
    """Take stock out for every line. If one fails, put back the lines already taken, then re-raise."""
    taken = []
    try:
        for line in lines:
            await inventory_client.stock_out(line.product_id, warehouse_id, line.quantity, f"Order {order_number}", token)
            taken.append(line)
    except (NotEnoughStock, HTTPException):
        for line in taken:
            await inventory_client.stock_in(
                line.product_id, warehouse_id, line.quantity, f"Order {order_number} failed, stock put back", token
            )
        raise


# ---------- preview ----------
@router.post("/preview", response_model=OrderPreview)
async def preview_order(data: PreviewRequest, user: dict = Depends(require_permission("order:create"))):
    """Check products and stock, and return prices and total. Nothing is saved or taken out."""
    token = user["token"]
    lines = await _build_items(data.items, token)
    await _check_stock(lines, data.warehouse_id, token)
    return {"items": lines, "total_amount": _total(lines)}


# ---------- place an order ----------
@router.post("", response_model=Order, status_code=status.HTTP_201_CREATED)
async def place_order(data: OrderCreate, user: dict = Depends(require_permission("order:create"))):
    token = user["token"]

    if await inventory_client.get_warehouse(data.warehouse_id, token) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Warehouse not found")

    lines = await _build_items(data.items, token)
    total = _total(lines)

    # One atomic MongoDB query checks the payment (exists, successful, unused, amount == total) and claims it.
    order_id = db_queries.new_order_id()
    if await db_queries.claim_payment(data.payment_id, order_id, total) is None:
        # Only when the claim fails: read the payment to give a clear reason.
        await _check_payment(data.payment_id, total)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment already used for another order")
    order_number = await db_queries.next_order_number()

    try:
        await _take_stock(lines, data.warehouse_id, order_number, token)
    except NotEnoughStock as error:
        await db_queries.release_payment(data.payment_id, order_id)
        sku = next(line.sku for line in lines if line.product_id == error.args[0])
        raise HTTPException(status.HTTP_409_CONFLICT, f"Not enough stock for {sku}")
    except HTTPException:
        await db_queries.release_payment(data.payment_id, order_id)
        raise

    order = Order(
        id=order_id,
        order_number=order_number,
        items=lines,
        total_amount=total,
        recipient=data.recipient,
        delivery_address=data.delivery_address,
        warehouse_id=data.warehouse_id,
        payment_id=data.payment_id,
        notes=data.notes,
        created_by=user["id"],
    )
    return await db_queries.create_order(order)


# ---------- list and get ----------
@router.get("", response_model=Page[Order], dependencies=[Depends(require_permission("order:read"))])
async def list_orders(
    status: OrderStatus | None = None,
    warehouse_id: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    filters = {"status": status, "warehouse_id": warehouse_id}
    total = await db_queries.count_orders(**filters)
    return {
        "items": await db_queries.list_orders(skip=(page - 1) * page_size, limit=page_size, **filters),
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": math.ceil(total / page_size),
    }


@router.get("/{order_id}", response_model=Order, dependencies=[Depends(require_permission("order:read"))])
async def get_order(order_id: str):
    order = await db_queries.get_order(order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return order


# ---------- cancel ----------
@router.post("/{order_id}/cancel", response_model=Order)
async def cancel_order(order_id: str, user: dict = Depends(require_permission("order:cancel"))):
    """placed -> cancelled: the stock goes back to the warehouse and the payment is refunded."""
    if await db_queries.get_order(order_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")

    # Atomic status change: only one cancel can get past this, so stock is never put back twice.
    order = await db_queries.cancel_order(order_id)
    if order is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Order is already cancelled")

    for line in order.items:
        await inventory_client.stock_in(
            line.product_id, order.warehouse_id, line.quantity, f"Cancel {order.order_number}", user["token"]
        )
    await db_queries.refund_payment(order.payment_id)
    return order
