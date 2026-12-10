"""Payment endpoints: pay (mock) and look up a payment.

There is no real payment gateway yet: a new payment is always successful.
The payment's id is then sent with POST /orders to place the order.
"""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.db import db_queries
from app.db.model import Payment, PaymentMethod
from app.routes.deps import require_permission

router = APIRouter(tags=["Payments"])


class PaymentCreate(BaseModel):
    """Body of POST /payments. Pay the total that POST /orders/preview returned."""

    amount: Decimal = Field(gt=0, decimal_places=2)
    method: PaymentMethod


@router.post("", response_model=Payment, status_code=status.HTTP_201_CREATED)
async def create_payment(data: PaymentCreate, user: dict = Depends(require_permission("order:create"))):
    payment = Payment(amount=data.amount, method=data.method, created_by=user["id"])
    return await db_queries.create_payment(payment)


@router.get("/{payment_id}", response_model=Payment)
async def get_payment(payment_id: str, user: dict = Depends(require_permission("order:read"))):
    """Admin sees any payment; everyone else only the payments they made."""
    payer = None if user["role"] == "admin" else user["id"]
    payment = await db_queries.get_payment(payment_id, payer)
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment not found")
    return payment
