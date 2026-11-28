"""提案生命周期。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list
from locks import (
    FROZEN_COUNCIL_REJECT_CODE,
    freeze_mutex_key,
    record_contention,
    release,
    try_acquire,
)
from policies import assert_proposal_status, assert_snapshot_status, quorum_ok

router = APIRouter(prefix="/api/proposals", tags=["proposals"])


def _frozen_http_error(conn, council, user: str, action: str, target: str) -> HTTPException:
    """冻结议事会拒写：双栏（议事会态 + 拒写码），审计留痕，正式提案零增。"""
    audit(conn, user, action, target, FROZEN_COUNCIL_REJECT_CODE)
    return HTTPException(
        409,
        detail={
            "message": "议事会冻结，禁止新开提案",
            "reject_code": FROZEN_COUNCIL_REJECT_CODE,
            "council_status": "frozen",
            "council_id": council["id"],
        },
    )


class ProposalIn(BaseModel):
    code: str
    council_id: int
    title: str
    body: str
    calldata_digest: str
    note: str = ""


class PublishIn(BaseModel):
    snapshot_id: int
    voting_secs: int = Field(ge=60, default=3600)


@router.get("")
def list_proposals(user=Depends(current_user)):
    with connect() as conn:
        rows = conn.execute(
            "SELECT p.*, c.status AS council_status "
            "FROM proposals p JOIN councils c ON c.id = p.council_id ORDER BY p.id DESC"
        ).fetchall()
        out = rows_to_list(rows)
        # 假灯在出数口熄灭：仅 active 议事会的 draft 才可公示
        for row in out:
            row["publishable"] = (
                row["status"] == "draft" and row["council_status"] == "active"
            )
        return out


@router.get("/{proposal_id}")
def get_proposal(proposal_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            raise HTTPException(404, "提案不存在")
        data = row_to_dict(row)
        council = conn.execute(
            "SELECT status FROM councils WHERE id=?", (data["council_id"],)
        ).fetchone()
        data["council_status"] = council["status"] if council else None
        data["publishable"] = (
            data["status"] == "draft" and data["council_status"] == "active"
        )
        data["ballots"] = rows_to_list(
            conn.execute(
                "SELECT * FROM ballots WHERE proposal_id=? ORDER BY id", (proposal_id,)
            ).fetchall()
        )
        return data


@router.post("")
def create_proposal(body: ProposalIn, user=Depends(require_roles("admin", "delegate"))):
    key = freeze_mutex_key(body.council_id)
    with connect() as conn:
        council = conn.execute(
            "SELECT * FROM councils WHERE id=?", (body.council_id,)
        ).fetchone()
        if council is None:
            raise HTTPException(404, "议事会不存在")

        # 甲路径：冻结态整笔拒写。审计留痕与 409 同连接提交，正式提案零增。
        if council["status"] != "active":
            err = _frozen_http_error(
                conn, council, user["username"], "proposal.create.blocked", body.code
            )
            conn.commit()
            raise err

        # 与冻结写口争「冻结议事会互斥」键；败方只留争用痕迹
        if not try_acquire(conn, key, user["username"], "proposal-create"):
            holder = conn.execute(
                "SELECT holder FROM resource_locks WHERE resource_key=?", (key,)
            ).fetchone()["holder"]
            record_contention(
                conn, key, holder, user["username"], "proposal.create",
                FROZEN_COUNCIL_REJECT_CODE,
            )
            audit(
                conn, user["username"], "proposal.create.blocked", body.code,
                FROZEN_COUNCIL_REJECT_CODE,
            )
            conn.commit()
            raise HTTPException(
                409,
                detail={
                    "message": "议事会冻结争用，禁止新开提案",
                    "reject_code": FROZEN_COUNCIL_REJECT_CODE,
                    "council_status": "frozen",
                    "council_id": body.council_id,
                },
            )
        try:
            # 持键复查：拿键期间议事会可能已被冻结写口改态，仓证同源
            council = conn.execute(
                "SELECT * FROM councils WHERE id=?", (body.council_id,)
            ).fetchone()
            if council["status"] != "active":
                err = _frozen_http_error(
                    conn, council, user["username"],
                    "proposal.create.blocked", body.code,
                )
                conn.commit()
                raise err
            if conn.execute("SELECT 1 FROM proposals WHERE code=?", (body.code,)).fetchone():
                raise HTTPException(409, "提案编号已存在")
            cur = conn.execute(
                "INSERT INTO proposals(code,council_id,snapshot_id,title,body,calldata_digest,status,author,created_at,note) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    body.code,
                    body.council_id,
                    None,
                    body.title,
                    body.body,
                    body.calldata_digest,
                    "draft",
                    user["username"],
                    time.time(),
                    body.note,
                ),
            )
            audit(conn, user["username"], "proposal.create", body.code, body.title)
            conn.commit()
        finally:
            # 创建为短事务持键：落库即释放，冻结写口随后可获键冻结
            release(conn, key, user["username"])
            conn.commit()
        return get_proposal(cur.lastrowid, user)


@router.post("/{proposal_id}/publish")
def publish_proposal(proposal_id: int, body: PublishIn, user=Depends(require_roles("admin", "delegate"))):
    with connect() as conn:
        prop = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        assert_proposal_status(prop, "draft")
        council = conn.execute("SELECT * FROM councils WHERE id=?", (prop["council_id"],)).fetchone()
        if council is None:
            raise HTTPException(404, "议事会不存在")
        if council["status"] != "active":
            audit(
                conn, user["username"], "proposal.publish.blocked", prop["code"],
                FROZEN_COUNCIL_REJECT_CODE,
            )
            conn.commit()
            raise HTTPException(
                409,
                detail={
                    "message": "议事会冻结，禁止公示提案",
                    "reject_code": FROZEN_COUNCIL_REJECT_CODE,
                    "council_status": "frozen",
                    "council_id": council["id"],
                },
            )
        snap = conn.execute("SELECT * FROM power_snapshots WHERE id=?", (body.snapshot_id,)).fetchone()
        assert_snapshot_status(snap, "frozen")
        if snap["council_id"] != prop["council_id"]:
            raise HTTPException(409, "快照与议事会不匹配")
        now = time.time()
        conn.execute(
            "UPDATE proposals SET status='voting', snapshot_id=?, published_at=?, voting_ends_at=? WHERE id=?",
            (body.snapshot_id, now, now + body.voting_secs, proposal_id),
        )
        audit(conn, user["username"], "proposal.publish", prop["code"], f"snap={body.snapshot_id}")
        conn.commit()
        return get_proposal(proposal_id, user)


@router.post("/{proposal_id}/tally")
def tally_proposal(proposal_id: int, user=Depends(require_roles("admin", "delegate"))):
    with connect() as conn:
        prop = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        assert_proposal_status(prop, "voting")
        if prop["voting_ends_at"] and time.time() < prop["voting_ends_at"]:
            raise HTTPException(409, "投票未结束")
        council = conn.execute("SELECT * FROM councils WHERE id=?", (prop["council_id"],)).fetchone()
        snap = conn.execute(
            "SELECT * FROM power_snapshots WHERE id=?", (prop["snapshot_id"],)
        ).fetchone()
        reached, passed = quorum_ok(
            prop["yes_power"],
            prop["no_power"],
            prop["abstain_power"],
            snap["total_power"],
            council["quorum_bps"],
            council["pass_bps"],
        )
        status = "passed" if passed else "failed"
        if not reached:
            status = "failed"
        conn.execute("UPDATE proposals SET status=? WHERE id=?", (status, proposal_id))
        audit(conn, user["username"], "proposal.tally", prop["code"], status)
        conn.commit()
        return get_proposal(proposal_id, user)


@router.post("/{proposal_id}/cancel")
def cancel_proposal(proposal_id: int, user=Depends(require_roles("admin", "guardian"))):
    with connect() as conn:
        prop = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        assert_proposal_status(prop, "draft", "published", "voting")
        conn.execute("UPDATE proposals SET status='cancelled' WHERE id=?", (proposal_id,))
        audit(conn, user["username"], "proposal.cancel", prop["code"], "取消")
        conn.commit()
        return get_proposal(proposal_id, user)
