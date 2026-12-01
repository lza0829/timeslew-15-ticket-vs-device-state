"""到站审计读面：跨 status / local / 再开 / 绑单互证，结论同屏对齐。

灯色不是修完标准；这里钉死数据层的灯/单一致性与两口径放行结论，前端只负责如实渲染。
"""
from __future__ import annotations

from tests.helpers import (
    POLICY_PHYSICAL,
    POLICY_TICKET,
    audit_row,
    close_ticket,
    force_arrival,
    get_device,
    open_ticket,
    rollback_ticket,
    set_policy,
)


def test_audit_flags_arrived_open_gap(client, raw_conn):
    """local==target 且单在途：arrived_open_gap=True，两口径结论同屏相反。"""
    set_policy(client, POLICY_TICKET)
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)

    row = audit_row(client, 1)
    assert row["arrived"] is True
    assert row["arrived_open_gap"] is True
    assert row["gap_ms"] == 0
    assert row["ticket_status"] == "在途"
    assert row["decision"][POLICY_PHYSICAL] == "放行"
    assert row["decision"][POLICY_TICKET] == "挡住"
    assert row["active_policy"] == POLICY_TICKET
    assert row["active_decision"] == "挡住"


def test_audit_light_consistent_while_ticket_open(client, raw_conn):
    """单在途期间灯必须是校时中（不得绿）；收口/回滚后灯纠回空闲，与单同屏一致。"""
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)
    row = audit_row(client, 1)
    assert row["sync_state"] == "校时中"
    assert row["light_consistent"] is True  # 在途 + 校时中 = 一致（不允许灯绿单挡）

    close_ticket(client, tid)
    row = audit_row(client, 1)
    assert row["open_ticket_id"] is None
    assert row["sync_state"] == "空闲"
    assert row["light_consistent"] is True
    assert row["arrived_open_gap"] is False


def test_audit_rollback_returns_to_pre_state(client, raw_conn):
    """回滚后审计行回到改前：无在途单、灯空闲、再开放行。"""
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)
    rollback_ticket(client, tid)
    row = audit_row(client, 1)
    assert row["open_ticket_id"] is None
    assert row["sync_state"] == "空闲"
    assert row["light_consistent"] is True
    assert row["active_decision"] == "放行"


def test_audit_active_decision_switches_with_policy(client, raw_conn):
    """同一夹具切口径，active_decision 随开关翻转，但两口径固定结论不漂移。"""
    tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, tid)

    set_policy(client, POLICY_TICKET)
    row_ticket = audit_row(client, 1)
    assert row_ticket["active_decision"] == "挡住"

    set_policy(client, POLICY_PHYSICAL)
    row_phys = audit_row(client, 1)
    assert row_phys["active_decision"] == "放行"
    # 固定口径结论不随开关变
    assert row_ticket["decision"] == row_phys["decision"]
    assert row_phys["decision"][POLICY_PHYSICAL] == "放行"
    assert row_phys["decision"][POLICY_TICKET] == "挡住"


def test_audit_gap_reflects_remaining_offset(client, raw_conn):
    """未到站时 gap_ms 等于 target-local，arrived=False，物理口径也判挡。"""
    set_policy(client, POLICY_PHYSICAL)
    tid = open_ticket(client, source_id=2).json()["id"]  # offset=40，未到站
    row = audit_row(client, 1)
    assert row["arrived"] is False
    assert row["gap_ms"] == 40
    assert row["decision"][POLICY_PHYSICAL] == "挡住"
    assert row["active_decision"] == "挡住"


def test_audit_after_physical_reopen_old_closed_new_open(client, raw_conn):
    """物理再开后审计：新单在途、旧单收口，在途单仍唯一，灯校时中。"""
    set_policy(client, POLICY_PHYSICAL)
    old_tid = open_ticket(client, source_id=2).json()["id"]
    force_arrival(client, raw_conn, old_tid)
    new_tid = open_ticket(client, source_id=2, expect=200).json()["id"]

    row = audit_row(client, 1)
    assert row["open_ticket_id"] == new_tid
    assert row["ticket_status"] == "在途"
    assert row["sync_state"] == "校时中"
    assert row["light_consistent"] is True

    tickets = client.get("/api/校时单").json()
    assert next(x for x in tickets if x["id"] == old_tid)["status"] == "已收口"
