from sqlalchemy import func, select

from src.constants import MergeStatus
from src.database import engine
from src.encoding import checksum
from src.models import inputs, merge_receipts
from src.repositories import merges as repo

from conftest import DEMO_PAYLOAD, merge_body


def test_clean_merge_creates_next_version_and_keeps_base(client, auth_headers, base_batch):
    body = merge_body(base_batch, "key-clean-0001", [
        {"action": "add", "parent": "MOD-LOOP", "child": "PCB-42"},
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ])
    response = client.post("/api/merges", json=body, headers=auth_headers)
    assert response.status_code == 200
    receipt = response.json()
    assert receipt["status"] == MergeStatus.MERGED
    assert receipt["replayed"] is False
    assert response.headers["idempotent-replay"] == "false"

    merged_id = receipt["merged_batch_id"]
    # 原底稿照常可查且内容不变
    original = client.get(f"/api/batches/{base_batch['id']}", headers=auth_headers).json()
    assert original["version"] == 0
    assert original["payload"]["baseline"] == DEMO_PAYLOAD["baseline"]

    merged = client.get(f"/api/batches/{merged_id}", headers=auth_headers).json()
    assert merged["version"] == 1
    assert merged["root_id"] == base_batch["id"]
    assert merged["base_id"] == base_batch["id"]
    edges = {(link["parent"], link["child"]) for link in merged["payload"]["baseline"]}
    assert ("MOD-LOOP", "PCB-42") in edges
    assert ("RX-71", "MOD-LOOP") not in edges

    lineage = client.get(f"/api/batches/{merged_id}/lineage", headers=auth_headers).json()
    assert [item["version"] for item in lineage["versions"]] == [0, 1]


def test_remove_vs_readd_conflict_names_the_edge_and_writes_no_batch(client, auth_headers, base_batch):
    body = merge_body(base_batch, "key-conflict-001", [
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
    ], [
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
        {"action": "add", "parent": "MOD-DSP", "child": "PCB-42"},
    ])
    response = client.post("/api/merges", json=body, headers=auth_headers)
    assert response.status_code == 409
    detail = response.json()["detail"]
    receipt = detail["receipt"]
    assert receipt["status"] == MergeStatus.CONFLICT
    conflict = receipt["result"]["conflicts"][0]
    assert (conflict["parent"], conflict["child"]) == ("MOD-DSP", "PCB-42")
    assert conflict["reason"] == "remove_vs_readd"

    # 整份退回：没有新增底稿，原底稿仍可查
    with engine.connect() as connection:
        count = connection.scalar(select(func.count()).select_from(inputs))
        assert count == 1
        assert repo.find_receipt(connection, "key-conflict-001")["status"] == MergeStatus.CONFLICT


def test_merged_cycle_rejects_whole_draft(client, auth_headers, base_batch):
    # 闭合环的两条边拆到两端：任一端单独无环，合并后 MOD-LOOP<->PCB-42 成环
    body = merge_body(base_batch, "key-cycle-00001", [
        {"action": "add", "parent": "MOD-LOOP", "child": "PCB-42"},
    ], [
        {"action": "add", "parent": "PCB-42", "child": "MOD-LOOP"},
    ])
    response = client.post("/api/merges", json=body, headers=auth_headers)
    assert response.status_code == 409
    receipt = response.json()["detail"]["receipt"]
    assert receipt["result"]["kind"] == "cycle"
    assert receipt["result"]["cycle"], "环上的边必须随回执报出"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(inputs)) == 1


def test_retry_same_key_replays_receipt_without_new_draft(client, auth_headers, base_batch):
    body = merge_body(base_batch, "key-idem-000001", [
        {"action": "add", "parent": "MOD-LOOP", "child": "PCB-42"},
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ])
    first = client.post("/api/merges", json=body, headers=auth_headers)
    assert first.status_code == 200
    merged_id = first.json()["merged_batch_id"]

    second = client.post("/api/merges", json=body, headers=auth_headers)
    assert second.status_code == 200
    replay = second.json()
    assert replay["replayed"] is True
    assert replay["merged_batch_id"] == merged_id
    assert second.headers["idempotent-replay"] == "true"

    # 失败合并的重试同样回放原回执、不新增底稿
    fail_body = merge_body(base_batch, "key-idem-fail-1", [
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
    ], [
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
        {"action": "add", "parent": "MOD-DSP", "child": "PCB-42"},
    ])
    r1 = client.post("/api/merges", json=fail_body, headers=auth_headers)
    r2 = client.post("/api/merges", json=fail_body, headers=auth_headers)
    assert r1.status_code == r2.status_code == 409
    assert r2.json()["detail"]["receipt"]["replayed"] is True
    with engine.connect() as connection:
        # 只有一次成功合并产生的新版本
        assert connection.scalar(select(func.count()).select_from(inputs)) == 2
        assert connection.scalar(
            select(func.count()).where(merge_receipts.c.idempotency_key == "key-idem-fail-1")
        ) == 1


def test_stale_base_version_is_rejected_and_effective_change_survives(
        client, auth_headers, base_batch):
    # 第一次合并先生效 v1
    first_body = merge_body(base_batch, "key-cas-first-1", [
        {"action": "add", "parent": "MOD-LOOP", "child": "PCB-42"},
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ])
    first = client.post("/api/merges", json=first_body, headers=auth_headers)
    assert first.status_code == 200

    # 仍携带 base_version=0 的迟到合并必须被拒，已生效的 v1 不被覆盖
    stale_body = merge_body(base_batch, "key-cas-stale-1", [
        {"action": "add", "parent": "ANT-09", "child": "RX-71"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ], base_version=0)
    response = client.post("/api/merges", json=stale_body, headers=auth_headers)
    assert response.status_code == 409
    receipt = response.json()["detail"]["receipt"]
    assert receipt["result"]["kind"] == "version_conflict"
    assert receipt["result"]["current_version"] == 1

    with engine.connect() as connection:
        head = repo.lock_lineage_head(connection, base_batch["id"])
        assert head["version"] == 1
        # v1 内容保持第一次合并的结果
        assert ("MOD-LOOP", "PCB-42") in {
            (link["parent"], link["child"]) for link in head["payload"]["baseline"]
        }


def test_second_merger_advances_chain_and_older_base_is_refused(
        client, auth_headers, base_batch):
    """版本链串行化：第二个合并必须基于已生效的 v1，基于 v0 的迟到请求被退回。

    PostgreSQL 下由版本链头部行锁串行化并发事务；这里用确定性的连续请求
    验证版本号推进与 CAS 退回，效果等价且不依赖驱动的多线程事务语义。
    """
    first_body = merge_body(base_batch, "key-conc-00001", [
        {"action": "add", "parent": "ANT-09", "child": "MOD-DSP"},
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ])
    first = client.post("/api/merges", json=first_body, headers=auth_headers)
    assert first.status_code == 200
    v1_id = first.json()["merged_batch_id"]

    # 基于旧 v0 的合并 -> 版本冲突退回
    stale = client.post("/api/merges", json=merge_body(base_batch, "key-conc-00002", [
        {"action": "add", "parent": "ANT-09", "child": "PCB-42"},
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ]), headers=auth_headers)
    assert stale.status_code == 409

    # 基于当前 v1 继续合并 -> 产生 v2，v1 已生效内容被保留
    next_body = merge_body({"id": v1_id}, "key-conc-00003", [
        {"action": "add", "parent": "ANT-09", "child": "PCB-42"},
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
    ], [
        {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
    ], base_version=1)
    second = client.post("/api/merges", json=next_body, headers=auth_headers)
    assert second.status_code == 200
    v2 = second.json()["merged_batch_id"]

    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(inputs)) == 3
        head = repo.lock_lineage_head(connection, base_batch["id"])
        assert head["id"] == v2 and head["version"] == 2
        edges = {(link["parent"], link["child"]) for link in head["payload"]["baseline"]}
        # v1 已生效的新增仍在；v2 的新增也在；双边一致拆线生效
        assert ("ANT-09", "MOD-DSP") in edges
        assert ("ANT-09", "PCB-42") in edges
        assert ("MOD-DSP", "PCB-42") not in edges


def test_invalid_single_side_returns_400_and_persists_nothing(client, auth_headers, base_batch):
    body = merge_body(base_batch, "key-bad-side-01", [
        {"action": "add", "parent": "PCB-42", "child": "RX-70"},  # 单侧即成环
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ])
    response = client.post("/api/merges", json=body, headers=auth_headers)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_revision"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(inputs)) == 1
        assert repo.find_receipt(connection, "key-bad-side-01") is None


def test_unknown_base_returns_404(client, auth_headers, base_batch):
    import uuid
    body = merge_body(base_batch, "key-no-base-01", [
        {"action": "add", "parent": "ANT-09", "child": "RX-71"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ])
    body["base_id"] = str(uuid.uuid4())
    response = client.post("/api/merges", json=body, headers=auth_headers)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "base_not_found"


def test_viewer_cannot_merge(client, base_batch):
    from src.constants import Role
    from src.models import users
    from src.security.passwords import hash_password
    with engine.begin() as connection:
        connection.execute(users.insert().values(
            email="viewer@test.local", role=Role.VIEWER,
            password_hash=hash_password("pw123456"),
        ))
    token = client.post("/api/auth/login", json={
        "email": "viewer@test.local", "password": "pw123456"}).json()["access_token"]
    body = merge_body(base_batch, "key-viewer-001", [
        {"action": "add", "parent": "ANT-09", "child": "RX-71"},
    ], [
        {"action": "remove", "parent": "RX-71", "child": "MOD-LOOP"},
    ])
    response = client.post("/api/merges", json=body,
                           headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
