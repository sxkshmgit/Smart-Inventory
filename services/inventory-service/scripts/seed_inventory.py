"""Create demo warehouses and opening stock, for local testing.

Needs auth-service (8002) and product-service (8003) running, and their seed scripts run first:
we log in as the seeded supplier, who owns the warehouses, and read the products from product-service.

Run from services/inventory-service:
    python -m scripts.seed_inventory

Safe to run more than once: warehouses and stock that already exist are skipped.
"""

import asyncio

import httpx

from app.core.config import settings
from app.core.database import close_db, connect_db
from app.db import db_queries
from app.db.model import Movement, MovementType, Warehouse

SEED_BY = "seed"
AUTH_SERVICE_URL = "http://localhost:8002"
SUPPLIER_EMAIL = "supplier@example.com"  # from auth-service/scripts/seed_users.py
SUPPLIER_PASSWORD = "Password123!"

# (name, location, opening quantity of every product)
WAREHOUSES = [
    ("Delhi Central", "Okhla Phase 2, New Delhi", 50),
    ("Mumbai West", "Andheri East, Mumbai", 30),
]


async def get_supplier_and_products() -> tuple[str, list[dict]]:
    """Log in as the seeded supplier. Return their id (they own the warehouses) and all active products."""
    async with httpx.AsyncClient(timeout=10) as client:
        login = await client.post(
            f"{AUTH_SERVICE_URL}/auth/login", json={"email": SUPPLIER_EMAIL, "password": SUPPLIER_PASSWORD}
        )
        login.raise_for_status()
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        me = await client.get(f"{AUTH_SERVICE_URL}/auth/me", headers=headers)
        me.raise_for_status()
        response = await client.get(
            f"{settings.PRODUCT_SERVICE_URL}/products",
            params={"status": "active", "page_size": 100},
            headers=headers,
        )
        response.raise_for_status()
        return me.json()["id"], response.json()["items"]


async def get_or_create_warehouse(name: str, location: str, owner_id: str) -> Warehouse:
    """Return the warehouse, creating it (owned by owner_id) only if it doesn't exist yet."""
    existing = await db_queries.get_warehouse_by_name(name)
    if existing:
        print(f"skip    warehouse {name}")
        return existing
    warehouse = await db_queries.create_warehouse(Warehouse(name=name, location=location, created_by=owner_id))
    print(f"created warehouse {name}")
    return warehouse


async def main() -> None:
    supplier_id, products = await get_supplier_and_products()
    await connect_db()
    await db_queries.create_indexes()
    try:
        for name, location, quantity in WAREHOUSES:
            warehouse = await get_or_create_warehouse(name, location, supplier_id)

            # Opening stock: the same steps as POST /inventory/stock/in.
            for product in products:
                if await db_queries.count_stock(product_id=product["id"], warehouse_id=warehouse.id):
                    print(f"skip    stock     {product['sku']} in {name}")
                    continue
                stock = await db_queries.stock_in(product["id"], warehouse.id, quantity)
                await db_queries.add_movement(
                    Movement(
                        product_id=product["id"],
                        warehouse_id=warehouse.id,
                        type=MovementType.IN,
                        quantity=quantity,
                        quantity_after=stock.quantity,
                        remarks="Opening stock",
                        performed_by=SEED_BY,
                    )
                )
                print(f"created stock     {product['sku']} in {name}: {quantity}")
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
