"""Explicit client creation. The caller owns the engine or MongoClient lifetime."""

from urllib.parse import quote_plus

from pymongo import MongoClient
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings


def postgres(settings: Settings) -> Engine:
    if settings.postgres_url:
        url = settings.postgres_url.get_secret_value()
    elif settings.coord_pg_password:
        url = URL.create(
            "postgresql+psycopg",
            username="coordinator",
            password=settings.coord_pg_password.get_secret_value(),
            host="127.0.0.1",
            port=settings.coord_pg_port,
            database="shramii",
        )
    else:
        raise ValueError("Configure PostgreSQL credentials")
    return create_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 5, "options": "-c timezone=UTC -c lock_timeout=5000"},
    )


def sessions(engine: Engine) -> sessionmaker:
    return sessionmaker(engine, expire_on_commit=False)


def mongo(settings: Settings) -> MongoClient:
    if settings.mongodb_url:
        uri = settings.mongodb_url.get_secret_value()
    elif settings.coord_mongo_password:
        password = quote_plus(settings.coord_mongo_password.get_secret_value())
        uri = f"mongodb://coordinator:{password}@127.0.0.1:{settings.coord_mongo_port}/?authSource=admin"
    else:
        raise ValueError("Configure MongoDB credentials")
    return MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=5000, timeoutMS=10000)


def verify(engine: Engine, client: MongoClient, database: str) -> None:
    with engine.connect() as connection:
        print("PostgreSQL", connection.scalar(text("SHOW server_version")))
    client[database].list_collection_names()
    print("MongoDB", client.server_info()["version"])
