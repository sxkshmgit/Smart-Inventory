"""Create one user per role, for local testing.

Run from services/auth-service:
    python -m scripts.seed_users

Safe to run more than once: users that already exist are skipped.
"""

import asyncio

from app.core.database import close_db, connect_db
from app.core.permissions import Role
from app.core.security import hash_password
from app.db import db_queries
from app.db.model import User

SEED_PASSWORD = "Password123!"

SEED_USERS = [
    ("admin@example.com", "Admin User", Role.ADMIN),
    ("supplier@example.com", "Supplier User", Role.SUPPLIER),
    ("customer@example.com", "Customer User", Role.CUSTOMER),
]


async def main() -> None:
    await connect_db()
    await db_queries.create_indexes()
    try:
        for email, full_name, role in SEED_USERS:
            if await db_queries.get_by_email(email):
                print(f"skip    {email} (already exists)")
                continue
            user = User(email=email, hashed_password=hash_password(SEED_PASSWORD), full_name=full_name, role=role)
            await db_queries.create(user)
            print(f"created {email} ({role})")
    finally:
        await close_db()
    print(f"\nAll seed users use the password: {SEED_PASSWORD}")


if __name__ == "__main__":
    asyncio.run(main())
