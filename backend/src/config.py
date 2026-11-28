import os

from sqlalchemy import URL


PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "local-merge-lab")
JWT_SECRET = os.environ.get("JWT_SECRET", "local-test-signing-secret-not-for-production-use")
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
SEED_DEMO = os.getenv("SEED_DEMO", "true").lower() == "true"
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "Xuzhe-lab-2026")
if len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET must contain at least 32 characters")

if "DB_DRIVER" in os.environ:
    DATABASE = URL.create(
        os.environ["DB_DRIVER"],
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.environ.get("DB_HOST", "db"),
        database=os.environ["DB_NAME"],
    )
else:
    # 本地无容器测试：进程内 SQLite，生产配置仍由 .env / compose 注入
    DATABASE = URL.create("sqlite+pysqlite", database=":memory:")

