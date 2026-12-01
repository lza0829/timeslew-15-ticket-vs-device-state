"""放行口径分叉断言 —— 正确性不变项：local==target 且单仍在途时，再开只能认一个口径。

同一夹具（local==target、单 status='在途'）：
  - 听物理到站口径：再开必须成功（旧单自动收口、新单在途）；
  - 单行在途口径：再开必须失败（409）；
  - 两侧回执相反，且任何时刻每设备在途单 ≤ 1。
"""
from __future__ import annotations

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
    set_policy,
    slew_to_arrival,
    write_stamp,
)


def _make_arrived_open(client, raw_conn, device_id=1):
    """制造「local==target 且单未收口」夹具，返回 (ticket, device)。"""
    r = open_ticket(client, device_id=device_id)
    tid = r.json()["id"]
    force_arrival(client, raw_conn, tid)
    t = client.get("/api/校时单").json()
    ticket = next(x for x in t if x["id"] == tid)
    device = get_device(client, device_id)
    assert device["local_ms"] == ticket["target_ms"]
    assert ticket["status"] == "在途"
    return ticket, device


def test_physical_policy_reopen_succeeds_when_arrived(client, raw_conn):
    set_policy(client, POLICY_PHYSICAL)
    ticket, device = _make_arrived_open(client, raw_conn)
    assert device["local_ms"] == ticket["target_ms"]

    # 走查：到站后先读单 status 与审计，再试再开
    row = audit_row(client, ticket["device_id"])
    assert row["arrived"] is True
    assert row["arrived_open_gap"] is True
    assert row["decision"][POLICY_PHYSICAL] == "放行"
    assert row["decision"][POLICY_TICKET] == "挡住"
    assert row["active_decision"] == "放行"

    r = open_ticket(client, device_id=ticket["device_id"], expect=200)
    new_ticket = r.json()
    assert new_ticket["id"] != ticket["id"]
    assert new_ticket["status"] == "在途"

    # 旧单必须已被自动收口，真源只有一个；在途单始终 ≤ 1
    tickets = client.get("/api/校时单").json()
    old = next(x for x in tickets if x["id"] == ticket["id"])
    assert old["status"] == "已收口"
    assert "物理到站自动收口" in (old["detail"] or "")
    assert len(open_ticket_count(client, ticket["device_id"])) == 1


def test_ticket_policy_reopen_blocked_when_arrived(client, raw_conn):
    set_policy(client, POLICY_TICKET)
    ticket, device = _make_arrived_open(client, raw_conn)

    row = audit_row(client, ticket["device_id"])
    assert row["arrived"] is True
    # 物理到站也不能让单行口径放行
    assert row["active_decision"] == "挡住"
    assert row["decision"][POLICY_TICKET] == "挡住"

    r = open_ticket(client, device_id=ticket["device_id"], expect=409)
    assert "在途" in r.json()["detail"]
    # 挡住后旧单原样在途，没有被偷偷收口
    tickets = client.get("/api/校时单").json()
    old = next(x for x in tickets if x["id"] == ticket["id"])
    assert old["status"] == "在途"
    assert len(open_ticket_count(client, ticket["device_id"])) == 1


def test_two_policies_opposite_receipts_on_same_fixture(client, raw_conn):
    """同一夹具两侧回执相反：物理放行 / 单行挡住。"""
    # 先在物理口径下放行
    set_policy(client, POLICY_PHYSICAL)
    ticket_a, _ = _make_arrived_open(client, raw_conn)
    ok = open_ticket(client, device_id=ticket_a["device_id"], expect=200)
    assert ok.json()["status"] == "在途"

    # 收口清理后重建同一夹具，切到单行口径必须挡
    close_ticket(client, ok.json()["id"])
    set_policy(client, POLICY_TICKET)
    ticket_b, _ = _make_arrived_open(client, raw_conn)
    blocked = open_ticket(client, device_id=ticket_b["device_id"], expect=409)
    assert blocked.status_code == 409


def test_physical_policy_still_blocks_before_arrival(client, raw_conn):
    """物理口径但 local 未到站：不能借口径提前放行。"""
    set_policy(client, POLICY_PHYSICAL)
    # 用备路源(offset=40)制造非零缺口，避免 offset=0 开单即到站
    r = open_ticket(client, source_id=2)
    tid = r.json()["id"]
    device = get_device(client, 1)
    tickets = client.get("/api/校时单").json()
    t = next(x for x in tickets if x["id"] == tid)
    assert device["local_ms"] != t["target_ms"]  # 尚未到站

    row = audit_row(client, 1)
    assert row["arrived"] is False
    assert row["active_decision"] == "挡住"
    open_ticket(client, source_id=2, expect=409)


def test_slew_then_reopen_physical_flow(client):
    """先拧表推进到站（真实拧表轨），再试再开，物理口径放行。"""
    set_policy(client, POLICY_PHYSICAL)
    tid = open_ticket(client, source_id=2).json()["id"]
    slew_to_arrival(client, tid)
    row = audit_row(client, 1)
    assert row["arrived"] is True
    new = open_ticket(client, source_id=2, expect=200).json()
    assert new["status"] == "在途"
    assert len(open_ticket_count(client, 1)) == 1


def test_status_then_local_ordering_physical(client, raw_conn):
    """先改 status 再改 local 的反向构造：仍只有 local==target 才触发放行。"""
    set_policy(client, POLICY_PHYSICAL)
    tid = open_ticket(client, source_id=2).json()["id"]
    # 先把单保持在途，local 仍偏离：挡
    open_ticket(client, source_id=2, expect=409)
    # 再把 local 拧到站
    force_arrival(client, raw_conn, tid)
    new = open_ticket(client, source_id=2, expect=200).json()
    assert new["status"] == "在途"


def test_no_open_ticket_always_reopenable(client):
    """没有在途单时两口径都应放行（无单可挡）。"""
    for policy in (POLICY_TICKET, POLICY_PHYSICAL):
        set_policy(client, policy)
        # 设备 1 无在途单（seed 后初始即空闲）
        assert open_ticket_count(client, 1) == []
        r = open_ticket(client, expect=200)
        close_ticket(client, r.json()["id"])
