import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# 必须在导入应用前确定测试数据库与关闭演示种子
os.environ.setdefault("SEED_DEMO", "false")
os.environ.setdefault("JWT_SECRET", "local-test-signing-secret-not-for-production-use")

from src.database import engine  # noqa: E402
from src.models import metadata  # noqa: E402
from src.security.passwords import hash_password  # noqa: E402
from src.models import users  # noqa: E402
from src.encoding import checksum, new_id, now_ms  # noqa: E402
from src.models import inputs  # noqa: E402
from src.constants import Role  # noqa: E402


DEMO_PAYLOAD = {
    "repair_ticket": "WT-TEST",
    "components": [
        {"code": "RX-70", "label": "接收器70", "category": "receiver"},
        {"code": "RX-71", "label": "接收器71", "category": "receiver"},
        {"code": "MOD-DSP", "label": "解码模块", "category": "module"},
        {"code": "MOD-LOOP", "label": "换板模块", "category": "module"},
        {"code": "PCB-42", "label": "电路板", "category": "part"},
        {"code": "ANT-09", "label": "线圈", "category": "part"},
    ],
    "baseline": [
        {"parent": "RX-70", "child": "MOD-DSP"},
        {"parent": "RX-70", "child": "MOD-LOOP"},
        {"parent": "RX-71", "child": "MOD-LOOP"},
        {"parent": "MOD-DSP", "child": "PCB-42"},
        {"parent": "MOD-LOOP", "child": "ANT-09"},
    ],
    "adjustments": [],
    "suspect": "PCB-42",
}


@pytest.fixture(scope="session")
def client():
    metadata.create_all(engine)
    from src.main import app
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_tables():
    # SQLite 默认不强制外键，按依赖顺序清空即可保证用例相互隔离
    order = ["run_evidence", "runs", "merge_receipts", "audit_events",
             "input_batches", "users"]
    with engine.begin() as connection:
        for table in order:
            connection.exec_driver_sql(f"DELETE FROM {table}")
    yield


@pytest.fixture()
def operator_token(client):
    with engine.begin() as connection:
        connection.execute(users.insert().values(
            email="operator@test.local", role=Role.OPERATOR,
            password_hash=hash_password("pw123456"),
        ))
    response = client.post("/api/auth/login", json={
        "email": "operator@test.local", "password": "pw123456",
    })
    return response.json()["access_token"]


@pytest.fixture()
def auth_headers(operator_token):
    return {"Authorization": f"Bearer {operator_token}"}


@pytest.fixture()
def base_batch():
    row = {
        "id": new_id(), "label": "测试底稿", "owner": "operator@test.local",
        "checksum": checksum(DEMO_PAYLOAD), "payload": DEMO_PAYLOAD,
        "is_demo": False, "created_at_ms": now_ms(),
        "version": 0, "root_id": None, "base_id": None,
    }
    with engine.begin() as connection:
        connection.execute(inputs.insert().values(**row))
    return row


def merge_body(base_batch, key, side_a, side_b, base_version=0):
    return {
        "base_id": base_batch["id"],
        "base_version": base_version,
        "idempotency_key": key,
        "side_a": side_a,
        "side_b": side_b,
    }
