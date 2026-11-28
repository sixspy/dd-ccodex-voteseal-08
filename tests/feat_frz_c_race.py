"""voteseal-08 红测三〈公示辛账〉：冻结与创建两路抢「冻结议事会互斥」，无锁不得双成。

双会话脚本挂 race_frozen_council：每轮新建 active 议事会，两个会话在屏障处同时
发起「冻结议事会」与「创建提案」。无互斥时两路双成，产出 frozen 会却带新 draft 的
幽灵态；互斥落地后每轮至多一成，且败方只留 lock_contention 争用痕迹，正式提案零幽灵。
本测独占测源 test_frz_c_race.db。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "test_frz_c_race.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402

pytestmark = pytest.mark.gong_shi_xin_zhang

ROUNDS = 8
MUTEX_PREFIX = "freeze:council:"


@pytest.fixture(scope="module")
def client():
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def _h(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _new_active_council(client, h, seq):
    r = client.post(
        "/api/councils",
        headers=h,
        json={
            "code": f"GOV-RACE-{int(time.time())}-{seq}",
            "title": f"争用议事会{seq}",
            "chain_id": 1,
            "note": "race_frozen_council",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_race_frozen_council_no_double_success(client):
    """race_frozen_council：冻结与创建并发，禁止双成；败方只留争用痕迹。"""
    admin_h = _h(client, "admin", "admin123")
    delegate_h = _h(client, "delegate", "delegate123")

    saw_contention = False
    for seq in range(ROUNDS):
        council_id = _new_active_council(client, admin_h, seq)
        barrier = threading.Barrier(2)
        results = {}

        def _body(r):
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            return data.get("detail", data) if isinstance(data, dict) else data

        def freeze_path():
            barrier.wait()
            r = client.post(f"/api/councils/{council_id}/freeze", headers=admin_h)
            results["freeze"] = (r.status_code, _body(r))

        def create_path():
            barrier.wait()
            r = client.post(
                "/api/proposals",
                headers=delegate_h,
                json={
                    "code": f"PROP-RACE-{int(time.time()*1000)}-{seq}",
                    "council_id": council_id,
                    "title": "争用幽灵提案",
                    "body": "race_frozen_council",
                    "calldata_digest": f"0xrace{seq}",
                },
            )
            results["create"] = (r.status_code, _body(r))

        t1 = threading.Thread(target=freeze_path, name="race_frozen_council.freeze")
        t2 = threading.Thread(target=create_path, name="race_frozen_council.create")
        t1.start(); t2.start()
        t1.join(timeout=30); t2.join(timeout=30)
        assert not t1.is_alive() and not t2.is_alive(), "双会话争用线程挂死"

        freeze_code, freeze_body = results["freeze"]
        create_code, create_body = results["create"]

        council = client.get(f"/api/councils/{council_id}", headers=admin_h).json()
        props = [
            p for p in client.get("/api/proposals", headers=admin_h).json()
            if p["council_id"] == council_id
        ]

        if freeze_code < 300:
            # 冻结一路 2xx：终态必为 frozen。此时幽灵不变量——
            # 并发的创建写口若也 2xx，就会在 frozen 会上落新 draft，必须零发生。
            assert council["status"] == "frozen"
            assert not (create_code < 300), (
                f"第{seq}轮无锁双成幽灵态：freeze={results['freeze']} create={results['create']}"
            )
            assert props == [], f"第{seq}轮冻结胜出却冒出提案：{props}"
            # 败方只留争用痕迹：双栏拒写码 + 议事会态
            assert create_body["reject_code"] == "FRZ-COUNCIL-PROPOSAL-BLOCKED"
            assert create_body["council_status"] == "frozen"
            saw_contention = True
        else:
            # 创建先持键胜：提案落库成功；冻结这一轮被互斥复查挡回（败方留痕，状态仍 active）
            assert create_code == 200, results["create"]
            assert len(props) == 1
            assert council["status"] == "active", "拒冻不得改议事会态"
            assert freeze_body["reject_code"] == "FRZ-COUNCIL-PROPOSAL-BLOCKED"
            saw_contention = True
            # 显式闭环：先取消正式提案，再冻结成功，终态回到「冻结会正式零提案」
            cr = client.post(f"/api/proposals/{props[0]['id']}/cancel", headers=admin_h)
            assert cr.status_code == 200, cr.text
            rf = client.post(f"/api/councils/{council_id}/freeze", headers=admin_h)
            assert rf.status_code == 200, rf.text
            assert rf.json()["status"] == "frozen"
            council = client.get(f"/api/councils/{council_id}", headers=admin_h).json()
            open_props = [
                p for p in client.get("/api/proposals", headers=admin_h).json()
                if p["council_id"] == council_id and p["status"] != "cancelled"
            ]
            assert open_props == [], "冻结终态正式提案必须清零"

        # 互斥键命名验收：冻结终态必须持有 freeze:council:{id}；拒冻轮则已释放待续
        locks = client.get("/api/locks", headers=admin_h).json()
        if council["status"] == "frozen":
            assert any(
                lk["resource_key"] == f"{MUTEX_PREFIX}{council_id}" for lk in locks
            ), "冻结终态须持有冻结议事会互斥键"

    # 多轮争用下至少出现一次败方留痕
    traces = client.get(
        "/api/locks/contention?resource_key_prefix=" + MUTEX_PREFIX, headers=admin_h
    ).json()
    assert traces, "争用败方必须留下 lock_contention 痕迹"
    assert all(t["resource_key"].startswith(MUTEX_PREFIX) for t in traces)
    assert saw_contention


def test_frozen_council_holds_mutex_key(client):
    """冻结态议事会须持续持有互斥键（跨表双写的仓证），激活后释放。"""
    h = _h(client, "admin", "admin123")
    council_id = _new_active_council(client, h, 999)
    r = client.post(f"/api/councils/{council_id}/freeze", headers=h)
    assert r.status_code == 200
    locks = client.get("/api/locks", headers=h).json()
    assert any(
        lk["resource_key"] == f"{MUTEX_PREFIX}{council_id}" for lk in locks
    ), "冻结落库须同事务双写互斥键"

    r = client.post(f"/api/councils/{council_id}/activate", headers=h)
    assert r.status_code == 200
    locks = client.get("/api/locks", headers=h).json()
    assert not any(
        lk["resource_key"] == f"{MUTEX_PREFIX}{council_id}" for lk in locks
    ), "激活须释放互斥键，恢复可建口径"
