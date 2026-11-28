"""voteseal-08 红测一〈公示辛账〉：冻结议事会下创建整笔拒写，正式提案零增（甲路径）。

事故复现：GOV-FROZEN 已冻结，委托人仍起草新提案。
本测独占测源 test_frz_c_write.db，只核议事会态与拒写码双栏，不涉挂票/计票/执行。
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

dbmod.DB_PATH = ROOT / "data" / "test_frz_c_write.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402

pytestmark = pytest.mark.gong_shi_xin_zhang

FROZEN_COUNCIL_ID = 3  # GOV-FROZEN，夹具内 status=frozen
REJECT_CODE = "FRZ-COUNCIL-PROPOSAL-BLOCKED"


@pytest.fixture(scope="module")
def client():
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def _h(client, username="delegate", password="delegate123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _formal_count(client, h, council_id):
    rows = client.get("/api/proposals", headers=h).json()
    return [r for r in rows if r["council_id"] == council_id]


def test_frozen_council_create_is_whole_write_rejection(client):
    """冻结议事会下创建：409 整笔拒写，双栏给议事会态与拒写码，正式表零增。"""
    h = _h(client)
    council = client.get(f"/api/councils/{FROZEN_COUNCIL_ID}", headers=h).json()
    assert council["status"] == "frozen"

    before = _formal_count(client, h, FROZEN_COUNCIL_ID)
    code = f"FRZ-W-{int(time.time() * 1000)}"
    r = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": code,
            "council_id": FROZEN_COUNCIL_ID,
            "title": "冻结会幽灵提案",
            "body": "应整笔拒写",
            "calldata_digest": "0xfrzwrite",
        },
    )
    assert r.status_code == 409, r.text
    payload = r.json()["detail"]
    # 秘书双栏：议事会态 + 拒写码
    assert payload["council_status"] == "frozen"
    assert payload["reject_code"] == REJECT_CODE

    after = _formal_count(client, h, FROZEN_COUNCIL_ID)
    assert len(after) == len(before), "正式提案必须零增，拒写不得留影子草案"
    assert all(row["code"] != code for row in after), "被拒编号不得出现在正式提案表"


def test_blocked_create_leaves_audit_trace_but_no_formal_row(client):
    """拒写须可复现、可点名：审计留 proposal.create.blocked，proposals 表零增。"""
    h = _h(client)
    before = len(client.get("/api/proposals", headers=h).json())
    code = f"FRZ-W2-{int(time.time() * 1000)}"
    r = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": code,
            "council_id": FROZEN_COUNCIL_ID,
            "title": "第二次拒写",
            "body": "留痕不落库",
            "calldata_digest": "0xfrzwrite2",
        },
    )
    assert r.status_code == 409
    assert r.json()["detail"]["reject_code"] == REJECT_CODE
    assert len(client.get("/api/proposals", headers=h).json()) == before

    audit_rows = client.get("/api/audit?action=proposal.create.blocked", headers=h).json()
    hits = [a for a in audit_rows if a["target"] == code]
    assert hits, "拒写必须留审计痕迹，动作 proposal.create.blocked"
    assert all(a["detail"] == REJECT_CODE for a in hits)


def test_activated_council_allows_create_again(client):
    """激活后才可建：解冻激活后同写口恢复，新建成功且正式提案 +1。"""
    ha = _h(client, "admin", "admin123")
    r = client.post(f"/api/councils/{FROZEN_COUNCIL_ID}/activate", headers=ha)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"

    h = _h(client)
    before = len(_formal_count(client, h, FROZEN_COUNCIL_ID))
    code = f"FRZ-W3-{int(time.time() * 1000)}"
    r = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": code,
            "council_id": FROZEN_COUNCIL_ID,
            "title": "激活后新建",
            "body": "应成功落库",
            "calldata_digest": "0xfrzok",
        },
    )
    assert r.status_code == 200, r.text
    row = r.json()
    assert row["status"] == "draft"
    assert row["code"] == code
    after = _formal_count(client, h, FROZEN_COUNCIL_ID)
    assert len(after) == before + 1

    # 复位夹具语义：先取消提案再冻结（冻结会正式零提案口径），随后再建必拒
    client.post(f"/api/proposals/{row['id']}/cancel", headers=ha)
    client.post(f"/api/councils/{FROZEN_COUNCIL_ID}/freeze", headers=ha)
    again = client.post(
        "/api/proposals",
        headers=h,
        json={
            "code": f"FRZ-W4-{int(time.time() * 1000)}",
            "council_id": FROZEN_COUNCIL_ID,
            "title": "再冻再拒",
            "body": "x",
            "calldata_digest": "0xfrzagain",
        },
    )
    assert again.status_code == 409
    assert again.json()["detail"]["reject_code"] == REJECT_CODE
