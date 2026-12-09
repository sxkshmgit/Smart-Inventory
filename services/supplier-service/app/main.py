"""Application entry point. Run with: uvicorn app.main:app --port 8006"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.database import close_db, connect_db
from app.db import db_queries
from app.routes import suppliers


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_db()
    await db_queries.create_indexes()
    yield
    await close_db()


app = FastAPI(
    title="Supplier-service",
    version="0.1.0",
    lifespan=lifespan,
)


app.include_router(suppliers.router, prefix="/suppliers")


@app.get("/health", tags=["Health"])
async def health():
    return {"status": "ok"}
