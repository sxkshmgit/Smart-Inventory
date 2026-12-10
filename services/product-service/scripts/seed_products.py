"""Create demo categories, subcategories and products, for local testing.

Needs auth-service (8002) running and its seed script run first: the products
belong to the seeded supplier, so we log in as them to get their id.

Run from services/product-service:
    python -m scripts.seed_products

Safe to run more than once: categories, subcategories and products that already exist are skipped.
"""

import asyncio
from decimal import Decimal

import httpx

from app.core.database import close_db, connect_db
from app.db import db_queries
from app.db.model import Category, Product
from app.routes.products import sku_prefix

SEED_BY = "seed"  # categories are admin-managed, so they keep this marker
AUTH_SERVICE_URL = "http://localhost:8002"
SUPPLIER_EMAIL = "supplier@example.com"  # from auth-service/scripts/seed_users.py
SUPPLIER_PASSWORD = "Password123!"


async def get_supplier_id() -> str:
    """Log in as the seeded supplier and return their user id: they own the seeded products."""
    async with httpx.AsyncClient(timeout=10) as client:
        login = await client.post(
            f"{AUTH_SERVICE_URL}/auth/login", json={"email": SUPPLIER_EMAIL, "password": SUPPLIER_PASSWORD}
        )
        login.raise_for_status()
        me = await client.get(
            f"{AUTH_SERVICE_URL}/auth/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"}
        )
        me.raise_for_status()
        return me.json()["id"]


# category -> its subcategories
CATEGORIES = {
    "Electronics": ["Mobiles", "Laptops"],
    "Grocery": ["Staples", "Beverages"],
    "Clothing": ["Topwear", "Bottomwear"],
}

# (category, subcategory, name, brand, cost_price, selling_price, tax %, unit, reorder level)
PRODUCTS = [
    ("Electronics", "Mobiles", "iPhone 15", "Apple", "60000.00", "79900.00", 18, "pcs", 5),
    ("Electronics", "Mobiles", "Samsung Galaxy S24", "Samsung", "55000.00", "74999.00", 18, "pcs", 5),
    ("Electronics", "Laptops", "MacBook Air M3", "Apple", "90000.00", "114900.00", 18, "pcs", 3),
    ("Electronics", "Laptops", "Dell Inspiron 15", "Dell", "45000.00", "58990.00", 18, "pcs", 3),
    ("Grocery", "Staples", "Basmati Rice 5kg", "India Gate", "400.00", "550.00", 5, "bag", 20),
    ("Grocery", "Staples", "Toor Dal 1kg", "Tata Sampann", "120.00", "165.00", 5, "kg", 30),
    ("Grocery", "Beverages", "Tata Tea Gold 500g", "Tata", "220.00", "290.00", 5, "box", 25),
    ("Grocery", "Beverages", "Coca-Cola 2L", "Coca-Cola", "70.00", "95.00", 12, "bottle", 50),
    ("Clothing", "Topwear", "Cotton T-Shirt", "Roadster", "250.00", "499.00", 12, "pcs", 15),
    ("Clothing", "Bottomwear", "Denim Jeans", "Levi's", "600.00", "1299.00", 12, "pcs", 10),
]


async def get_or_create_category(name: str, parent: Category | None = None) -> Category:
    """Return the category (or subcategory, if parent is given), creating it only if it doesn't exist yet."""
    parent_id = parent.id if parent else None
    label = f"{parent.name} > {name}" if parent else name
    existing = await db_queries.get_category_by_name(name, parent_id)
    if existing:
        print(f"skip    category {label}")
        return existing
    category = await db_queries.create_category(Category(name=name, parent_id=parent_id, created_by=SEED_BY))
    print(f"created category {label}")
    return category


async def main() -> None:
    supplier_id = await get_supplier_id()
    await connect_db()
    await db_queries.create_indexes()
    try:
        # 1. Categories and their subcategories first: every product needs them.
        categories = {}
        subcategories = {}
        for category_name, sub_names in CATEGORIES.items():
            category = await get_or_create_category(category_name)
            categories[category_name] = category
            for sub_name in sub_names:
                subcategories[sub_name] = await get_or_create_category(sub_name, category)

        # 2. Products, with a SKU made the same way as POST /products.
        for category_name, sub_name, name, brand, cost, selling, tax, unit, reorder in PRODUCTS:
            if await db_queries.get_product_by_name(name):
                print(f"skip    product  {name}")
                continue
            category = categories[category_name]
            subcategory = subcategories[sub_name]
            prefix = sku_prefix(category.name)
            sku = f"{prefix}-{await db_queries.next_sequence(prefix):06d}"
            product = Product(
                sku=sku,
                name=name,
                category_id=category.id,
                category_name=category.name,
                subcategory_id=subcategory.id,
                subcategory_name=subcategory.name,
                brand=brand,
                cost_price=Decimal(cost),
                selling_price=Decimal(selling),
                tax_percentage=tax,
                unit=unit,
                reorder_level=reorder,
                created_by=supplier_id,
                updated_by=supplier_id,
            )
            await db_queries.create(product)
            print(f"created product  {name} ({sku})")
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
