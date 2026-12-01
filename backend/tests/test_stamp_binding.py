"""写戳绑单对拍 —— 到站未收口夹具下，戳绑哪张单、跟新钟还是跟旧钟，必须可核。

不变项：
  - 写戳只绑 status='在途' 的单；已收口/已回滚单绝不被新戳绑定；
  - 物理口径再开自动收口旧单后，新戳绑的是新在途单，绝不仍绑旧单；
  - 单行口径挡住再开时，戳继续绑那张仍在途的旧单；
  - 跟新钟→stamp_ms=target；跟旧钟→stamp_ms=local；无在途单→ticket_id 为空。
"""
from __future__ import annotations

from tests.helpers import (
    POLICY_PHYSICAL,
    POLICY_TICKET,
    close_ticket,
    force_arrival,
    get_device,
    latest_stamp,
    open_ticket,
    open_ticket_count,
    rollback_ticket,
    set_policy,
    write_stamp,
)


def _arrived_fixture(client, raw_conn, source_id=2):
    tid = open_ticket(client, source_id=source_id).json()["id"]
    force_arrival(client, raw_conn, tid)
    return tid


def test_stamp_follows_new_clock_binds_open_ticket(client, raw_conn):
    """跟新钟 + 在途单：戳值=target，且绑当前在途单。"""
    client.patch("/api/钟规", json={"stamp_follow": "跟新钟"})
    tid = open_ticket(client, source_id=2).json()["id"]
    tickets = client.get("/api/校时单").json()
    target = next(x for x in tickets if x["id"] == tid)["target_ms"]

    s = write_stamp(client).json()
    assert s["ticket_id"] == tid
    assert s["stamp_ms"] == target
    assert s["follow"] == "跟新钟"


def test_stamp_follows_old_clock_uses_local(client, raw_conn):
    """跟旧钟 + 在途单：戳值=local（即便未到站），仍绑在途单。"""
    client.patch("/api/钟规", json={"stamp_follow": "跟旧钟"})
    tid = open_ticket(client, source_id=2).json()["id"]
    local = get_device(client, 1)["local_ms"]

    s = write_stamp(client).json()
    assert s["ticket_id"] == tid
    assert s["stamp_ms"] == local
    assert s["follow"] == "跟旧钟"


def test_physical_reopen_new_stamp_binds_new_ticket_not_old(client, raw_conn):
    """物理口径到站再开后写戳：必须绑新在途单，不允许仍绑已自动收口的旧单。"""
    set_policy(client, POLICY_PHYSICAL)
    client.patch("/api/钟规", json={"stamp_follow": "跟新钟"})
    old_tid = _arrived_fixture(client, raw_conn)

    new_ticket = open_ticket(client, source_id=2, expect=200).json()
    new_tid = new_ticket["id"]
    assert new_tid != old_tid

    s = write_stamp(client).json()
    assert s["ticket_id"] == new_tid, "再开后写戳必须绑新单，不能仍绑旧单"
    assert s["stamp_ms"] == new_ticket["target_ms"]

    # 旧单已收口，库里任何新戳都不会再指向它
    stamps = client.get("/api/写戳").json()
    assert all(x["ticket_id"] != old_tid for x in stamps), "已收口旧单不得被任何戳绑定"


def test_ticket_policy_blocked_stamp_keeps_binding_old_ticket(client, raw_conn):
    """单行口径再开被挡：单仍在途，戳继续绑旧单，回执与物理口径相反。"""
    set_policy(client, POLICY_TICKET)
    client.patch("/api/钟规", json={"stamp_follow": "跟新钟"})
    old_tid = _arrived_fixture(client, raw_conn)

    open_ticket(client, source_id=2, expect=409)  # 挡住，单未收口
    s = write_stamp(client).json()
    assert s["ticket_id"] == old_tid, "单行口径挡住再开时戳必须仍绑那张在途旧单"
    assert len(open_ticket_count(client, 1)) == 1


def test_stamp_never_binds_closed_or_rolled_back_ticket(client, raw_conn):
    """收口/回滚后写戳：ticket_id 必须为空（无在途单可绑）。"""
    client.patch("/api/钟规", json={"stamp_follow": "跟新钟"})
    tid = open_ticket(client, source_id=2).json()["id"]
    close_ticket(client, tid)
    s = write_stamp(client).json()
    assert s["ticket_id"] is None

    tid2 = open_ticket(client, source_id=2).json()["id"]
    rollback_ticket(client, tid2)
    s2 = write_stamp(client).json()
    assert s2["ticket_id"] is None
    # 跟新钟但无在途单时退化为本地钟
    assert s2["stamp_ms"] == get_device(client, 1)["local_ms"]


def test_stamp_pair_opposite_binding_across_policies_same_fixture(client, raw_conn):
    """同一到站未收口夹具，两口径各写一戳，绑单结论相反且都可核。"""
    # 物理口径：再开放行 → 戳绑新单
    set_policy(client, POLICY_PHYSICAL)
    client.patch("/api/钟规", json={"stamp_follow": "跟新钟"})
    old_a = _arrived_fixture(client, raw_conn)
    new_a = open_ticket(client, source_id=2, expect=200).json()["id"]
    stamp_a = write_stamp(client).json()
    assert stamp_a["ticket_id"] == new_a and stamp_a["ticket_id"] != old_a
    close_ticket(client, new_a)

    # 单行口径：再开挡住 → 戳绑旧在途单
    set_policy(client, POLICY_TICKET)
    old_b = _arrived_fixture(client, raw_conn)
    open_ticket(client, source_id=2, expect=409)
    stamp_b = write_stamp(client).json()
    assert stamp_b["ticket_id"] == old_b

    # 两条戳的绑单真源不同，回执相反，落库可复核
    assert stamp_a["ticket_id"] != stamp_b["ticket_id"]
