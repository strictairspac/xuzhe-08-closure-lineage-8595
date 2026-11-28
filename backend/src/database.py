from redis import Redis
from sqlalchemy import create_engine, text

from src.config import DATABASE, PROJECT, REDIS_URL


if DATABASE.get_backend_name() == "sqlite":
    # 内存 SQLite 需共享单一连接，否则每个连接拿到的是互不可见的空库
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        DATABASE,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
else:
    engine = create_engine(DATABASE, pool_pre_ping=True, pool_size=6, max_overflow=4)
cache = Redis.from_url(REDIS_URL, socket_timeout=2, socket_connect_timeout=2)
worker_key = f"{PROJECT}:worker"


def dependencies_ready() -> None:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    cache.ping()
