"""双人同时收口与再开、半截脏状态回滚。

不变项：
  - 任何时刻每设备在途单 ≤ 1（部分唯一索引 + 计数兜底，绝不双花）；
  - 半路失败整笔事务回滚，结论回到改前（旧单仍在途、设备灯仍是校时中）；
  - 物理口径下并发收口与再开，结论唯一，不允许「灯绿单仍挡」或两张在途单。
"""
from __future__ import annotations

import threading

import pytest

from tests.helpers import (
    POLICY_PHYSICAL,
    POLICY_TICKET,
    audit_row,
    close_ticket,
    force_arrival,
    get_device,
    open_ticket,
    open_ticket_count,
    rollback_ticket,
    set_policy,
)


def _add_second_device(raw_conn):
    raw_conn.execute(
        "INSERT INTO devices(name, local_ms, drift_ppm, sync_state, note) VALUES (?,?,?,?,?)",
        ("并发探针-C", 1_700_000_000_000, 0, "空闲", "并发夹具"),
    )
    raw_conn.commit()
    return raw_conn.execute("SELECT id FROM devices WHERE name='并发探针-C'").fetchone()["id"]


def test_concurrent_reopen_physical_only_one_wins(client, raw_conn):
    """物理口径到站未收口：两个线程同时再开，只能一张新单成功，另一张 409。"""
    set_policy(client, POLICY_PHYSICAL)
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)

    results = []

    def worker():
        r = client.post("/api/校时单", json={"device_id": 1, "source_id": 2, "mode": "缓变"})
        results.append((r.status_code, r.json() if r.status_code == 200 else r.json().get("detail")))

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start(); t2.start(); t1.join(); t2.join()

    statuses = sorted(s for s, _ in results)
    assert statuses == [200, 409], results
    # 关键不变项：在途单始终只有一张
    opens = open_ticket_count(client, 1)
    assert len(opens) == 1
    # 旧单已被自动收口，没有双花
    tickets = client.get("/api/校时单").json()
    old = next(x for x in tickets if x["id"] == tid)
    assert old["status"] == "已收口"


def test_concurrent_close_and_reopen_physical(client, raw_conn):
    """人工收口与物理再开同时发生：收口与自动收口不冲突，最终只剩一张在途或零张，绝不两张。"""
    set_policy(client, POLICY_PHYSICAL)
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)

    out = {}

    def do_close():
        r = client.post(f"/api/校时单/{tid}/收口")
        out["close"] = r.status_code

    def do_reopen():
        r = client.post("/api/校时单", json={"device_id": 1, "source_id": 2, "mode": "缓变"})
        out["reopen"] = r.status_code

    t1 = threading.Thread(target=do_close)
    t2 = threading.Thread(target=do_reopen)
    t1.start(); t2.start(); t1.join(); t2.join()

    assert len(open_ticket_count(client, 1)) <= 1
    # 收口要么成功（200），要么因被并发先收而 409；二者皆合法，但不能 500
    assert out["close"] in (200, 409)
    assert out["reopen"] in (200, 409)
    # 至少一个动作落地，且没有产生半截脏状态
    assert 200 in out.values()


def test_concurrent_reopen_ticket_policy_both_blocked(client, raw_conn):
    """单行口径到站未收口：并发再开两路都必须挡。"""
    set_policy(client, POLICY_TICKET)
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)

    results = []

    def worker():
        r = client.post("/api/校时单", json={"device_id": 1, "source_id": 2, "mode": "缓变"})
        results.append(r.status_code)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start(); t2.start(); t1.join(); t2.join()

    assert results == [409, 409]
    assert len(open_ticket_count(client, 1)) == 1
    tickets = client.get("/api/校时单").json()
    assert next(x for x in tickets if x["id"] == tid)["status"] == "在途"


def test_rollback_restores_pre_change_conclusion(client, raw_conn):
    """到站未收口 → 失败回滚：状态/灯回到改前（空闲、无在途单），再开回到无单可挡。"""
    set_policy(client, POLICY_PHYSICAL)
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)
    assert get_device(client, 1)["sync_state"] == "校时中"

    rollback_ticket(client, tid)
    device = get_device(client, 1)
    assert device["sync_state"] == "空闲"  # 灯纠回
    assert open_ticket_count(client, 1) == []
    row = audit_row(client, 1)
    assert row["open_ticket_id"] is None
    assert row["active_decision"] == "放行"  # 回退后再开结论回到改前
    # 回退后可正常开新单
    assert open_ticket(client, source_id=2, expect=200).json()["status"] == "在途"


def test_reopen_transaction_rolls_back_on_failure(client, raw_conn):
    """半截脏状态回滚：物理再开依赖 db() 的原子事务——收口后任一步失败，旧单回到改前。

    直接驱动与 syncs.open_ticket 同一个 db() 上下文：在同一事务里先收口旧单再主动抛错，
    验证 with db() 整体 rollback，旧单仍是在途、设备灯仍是校时中（结论回到改前）。
    """
    from app.db import db

    set_policy(client, POLICY_PHYSICAL)
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)
    assert get_device(client, 1)["sync_state"] == "校时中"

    # 模拟再开事务：自动收口已执行，但后续插入/提交前失败
    with pytest.raises(RuntimeError):
        with db() as conn:
            conn.execute(
                "UPDATE sync_tickets SET status=?, closed_at=? WHERE id=?",
                ("已收口", "2026-01-01T00:00:00Z", tid),
            )
            conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("空闲", 1))
            raise RuntimeError("模拟再开后半截故障")

    # 回滚后通过 HTTP 旁读：旧单仍在途、灯仍是校时中，没有半截收口泄露
    tickets = client.get("/api/校时单").json()
    original = next(x for x in tickets if x["id"] == tid)
    assert original["status"] == "在途", "事务回滚后旧单必须仍是在途"
    assert get_device(client, 1)["sync_state"] == "校时中", "灯不得假装已收口"
    # 再开结论仍是物理放行（夹具未被破坏），故障解除后可正常再开
    row = audit_row(client, 1)
    assert row["arrived"] is True and row["active_decision"] == "放行"
    ok = open_ticket(client, source_id=2, expect=200)
    assert ok.json()["status"] == "在途"
    assert len(open_ticket_count(client, 1)) == 1


def test_two_devices_concurrent_reopen_independent(client, raw_conn):
    """两台设备并发再开互不串扰，各自至多一张在途单。"""
    dev2 = _add_second_device(raw_conn)
    set_policy(client, POLICY_PHYSICAL)
    t1 = open_ticket(client, device_id=1, source_id=2).json()["id"]
    t2 = open_ticket(client, device_id=dev2, source_id=1).json()["id"]
    force_arrival(client, raw_conn, t1)
    force_arrival(client, raw_conn, t2)

    out = {}

    def reopen(dev, key):
        r = client.post("/api/校时单", json={"device_id": dev, "source_id": 2, "mode": "缓变"})
        out[key] = r.status_code

    th1 = threading.Thread(target=reopen, args=(1, "d1"))
    th2 = threading.Thread(target=reopen, args=(dev2, "d2"))
    th1.start(); th2.start(); th1.join(); th2.join()

    assert out == {"d1": 200, "d2": 200}
    assert len(open_ticket_count(client, 1)) == 1
    assert len(open_ticket_count(client, dev2)) == 1
