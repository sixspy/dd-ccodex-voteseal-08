"""资源争用锁。"""
from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user
from db import audit, connect, row_to_dict, rows_to_list

router = APIRouter(prefix="/api/locks", tags=["locks"])

# voteseal-08 冻结议事会互斥：冻结写口与提案创建写口争抢同一键
FROZEN_COUNCIL_REJECT_CODE = "FRZ-COUNCIL-PROPOSAL-BLOCKED"
FREEZE_MUTEX_PREFIX = "freeze:council:"


def freeze_mutex_key(council_id: int) -> str:
    return f"{FREEZE_MUTEX_PREFIX}{council_id}"


def record_contention(
    conn,
    resource_key: str,
    winner_holder: str,
    loser_holder: str,
    action: str,
    reject_code: str,
) -> None:
    """败方只留争用痕迹，不写业务正式表。"""
    conn.execute(
        "INSERT INTO lock_contention(resource_key,winner_holder,loser_holder,"
        "action,reject_code,created_at) VALUES(?,?,?,?,?,?)",
        (resource_key, winner_holder, loser_holder, action, reject_code, time.time()),
    )


class LockBody(BaseModel):
    resource_key: str
    reason: str = ""


def try_acquire(conn, resource_key: str, holder: str, reason: str = "") -> bool:
    existing = conn.execute(
        "SELECT * FROM resource_locks WHERE resource_key=?", (resource_key,)
    ).fetchone()
    if existing and existing["holder"] != holder:
        return False
    if existing:
        return True
    try:
        # 原子获键：并发下靠 UNIQUE 裁决，撞键即视为争用失败，而非 500
        conn.execute(
            "INSERT INTO resource_locks(resource_key,holder,reason,created_at) VALUES(?,?,?,?)",
            (resource_key, holder, reason, time.time()),
        )
    except Exception:
        return False
    return True


def release(conn, resource_key: str, holder: str | None = None) -> None:
    if holder:
        conn.execute(
            "DELETE FROM resource_locks WHERE resource_key=? AND holder=?",
            (resource_key, holder),
        )
    else:
        conn.execute("DELETE FROM resource_locks WHERE resource_key=?", (resource_key,))


@router.get("")
def list_locks(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM resource_locks ORDER BY id DESC").fetchall())


@router.get("/contention")
def list_contention(resource_key_prefix: str = "", user=Depends(current_user)):
    """争用痕迹：败方留痕查询，供交班点名互斥键与拒写码。"""
    with connect() as conn:
        if resource_key_prefix:
            rows = conn.execute(
                "SELECT * FROM lock_contention WHERE resource_key LIKE ? ORDER BY id DESC",
                (resource_key_prefix + "%",),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM lock_contention ORDER BY id DESC"
            ).fetchall()
        return rows_to_list(rows)


@router.post("/acquire")
def acquire_lock(body: LockBody, user=Depends(current_user)):
    with connect() as conn:
        ok = try_acquire(conn, body.resource_key, user["username"], body.reason)
        if not ok:
            row = conn.execute(
                "SELECT * FROM resource_locks WHERE resource_key=?", (body.resource_key,)
            ).fetchone()
            raise HTTPException(409, f"资源已被占用：{row['holder']}")
        audit(conn, user["username"], "lock.acquire", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True, "resource_key": body.resource_key}


@router.post("/release")
def release_lock(body: LockBody, user=Depends(current_user)):
    with connect() as conn:
        release(conn, body.resource_key, user["username"])
        audit(conn, user["username"], "lock.release", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True}
