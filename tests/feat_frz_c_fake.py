"""voteseal-08 红测二〈公示辛账〉：提案页不得把冻结议事会提案当成可公示假绿。

事故复现：议事会冻结后，既有 draft 提案在提案页仍亮「公示投票」假绿灯，
点下去才被后端 409。假灯须在跨模块出数口（quorum 矩阵/提案出数）熄灭，
不靠同模块置灰动画。本测独占测源 test_frz_c_fake.db。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "test_frz_c_fake.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402

pytestmark = pytest.mark.gong_shi_xin_zhang

REJECT_CODE = "FRZ-COUNCIL-PROPOSAL-BLOCKED"


@pytest.fixture(scope="module")
def client():
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def _h(client, username="admin", password="admin123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _make_active_council_draft(client, h, council_id):
    code = f"FRZ-FAKE-{int(time.time() * 1000)}-{os.urandom(2).hex()}"
    r = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": code,
            "council_id": council_id,
            "title": "将被冻结会卡住的草稿",
            "body": "冻结后不得再亮公示灯",
            "calldata_digest": "0xfakegreen",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_proposal_list_marks_frozen_council_draft_not_publishable(client):
    """提案列表出数必须带 council_status 与 publishable；冻结会 draft 不得为可公示假绿。"""
    h = _h(client)
    # GOV-LAB(id=2) 先 active 建草稿，再冻结，制造「冻结会里的正式 draft」。
    # 冻结互斥要求先取消未结 draft；为保留冻结会 draft 出数样本，改走直接置态夹具：
    # 先取消、冻结成功，再通过后台同连接把该 draft 还原为历史冻结会 draft（仅测试夹具）。
    council_id = 2
    prop = _make_active_council_draft(client, h, council_id)
    client.post(f"/api/proposals/{prop['id']}/cancel", headers=h)
    fr = client.post(f"/api/councils/{council_id}/freeze", headers=h)
    assert fr.status_code == 200
    assert fr.json()["status"] == "frozen"

    # 夹具：模拟「冻结前已存在、冻结时未走完取消」的历史 draft 行（假绿出数对象）
    import db as dbmod
    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE proposals SET status='draft' WHERE id=?", (prop["id"],)
        )
        conn.commit()

    rows = client.get("/api/proposals", headers=h).json()
    row = next(r for r in rows if r["id"] == prop["id"])
    assert row["council_status"] == "frozen"
    assert row["publishable"] is False, "冻结会 draft 亮可公示灯即假绿"

    # 实际点公示必须被拒，且双栏带议事会态与拒写码
    pr = client.post(
        f"/api/proposals/{prop['id']}/publish",
        headers=h,
        json={"snapshot_id": 1, "voting_secs": 60},
    )
    assert pr.status_code == 409
    assert pr.json()["detail"]["reject_code"] == REJECT_CODE
    assert pr.json()["detail"]["council_status"] == "frozen"


def test_quorum_matrix_carries_council_status_and_publishable(client):
    """法定人数矩阵（跨模块出数口）须带议事会态与 publishable，假灯不得只在同模块熄灭。"""
    h = _h(client)
    matrix = client.get("/api/quorum/council/2/matrix", headers=h).json()
    assert matrix["council_status"] == "frozen"
    for item in matrix["items"]:
        if item["status"] == "draft":
            assert item["publishable"] is False, "矩阵把冻结会 draft 标可公示即假绿"
            assert item["council_status"] == "frozen"


def test_active_council_draft_still_publishable(client):
    """对照：active 议事会的 draft 仍须 publishable=true，防止误伤正常公示链路。"""
    h = _h(client)
    prop = _make_active_council_draft(client, h, 1)  # GOV-MAIN active
    rows = client.get("/api/proposals", headers=h).json()
    row = next(r for r in rows if r["id"] == prop["id"])
    assert row["council_status"] == "active"
    assert row["publishable"] is True

    matrix = client.get("/api/quorum/council/1/matrix", headers=h).json()
    assert matrix["council_status"] == "active"
    item = next(i for i in matrix["items"] if i["proposal_id"] == prop["id"])
    assert item["publishable"] is True
