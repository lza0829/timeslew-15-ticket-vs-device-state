"""测试用领域操作封装：拧表到站、切口径、开/收/滚、再开、写戳，全部走 HTTP。"""
from __future__ import annotations

POLICY_TICKET = "单行在途"
POLICY_PHYSICAL = "听物理到站"


def set_policy(client, policy: str):
    r = client.patch("/api/钟规", json={"reopen_policy": policy})
    assert r.status_code == 200, r.text
    assert r.json()["reopen_policy"] == policy


def get_rules(client):
    return client.get("/api/钟规").json()


def get_device(client, device_id: int):
    return client.get(f"/api/设备/{device_id}").json()


def open_ticket(client, device_id: int = 1, source_id: int = 1, mode: str = "缓变",
                expect: int = 200):
    r = client.post("/api/校时单", json={"device_id": device_id, "source_id": source_id, "mode": mode})
    assert r.status_code == expect, r.text
    return r


def close_ticket(client, ticket_id: int, expect: int = 200):
    r = client.post(f"/api/校时单/{ticket_id}/收口")
    assert r.status_code == expect, r.text
    return r


def rollback_ticket(client, ticket_id: int, expect: int = 200):
    r = client.post(f"/api/校时单/{ticket_id}/失败回滚")
    assert r.status_code == expect, r.text
    return r


def slew_to_arrival(client, ticket_id: int):
    """把在途缓变单一路拧到 local==target。"""
    tickets = client.get("/api/校时单").json()
    t = next(x for x in tickets if x["id"] == ticket_id)
    device = get_device(client, t["device_id"])
    gap = t["target_ms"] - device["local_ms"]
    step = 500 if gap >= 0 else -500
    guard = 0
    while device["local_ms"] != t["target_ms"]:
        r = client.post(f"/api/拧表/{ticket_id}", json={"apply_ms": abs(step)})
        assert r.status_code == 200, r.text
        device = get_device(client, t["device_id"])
        guard += 1
        assert guard < 1000, "拧表无法到站"
    return device


def force_arrival(client, raw_conn, ticket_id: int):
    """不依赖拧表，直接把 local 钉到 target（模拟缓变已到站但单未收口）。"""
    t = raw_conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
    raw_conn.execute("UPDATE devices SET local_ms=? WHERE id=?", (t["target_ms"], t["device_id"]))
    raw_conn.commit()
    device = get_device(client, t["device_id"])
    assert device["local_ms"] == t["target_ms"]
    return device


def write_stamp(client, device_id: int = 1, expect: int = 200):
    r = client.post("/api/写戳", json={"device_id": device_id, "payload": "对拍事件"})
    assert r.status_code == expect, r.text
    return r


def open_ticket_count(client, device_id: int = 1):
    rows = client.get("/api/校时单").json()
    return [x for x in rows if x["device_id"] == device_id and x["status"] == "在途"]


def latest_stamp(client):
    return client.get("/api/写戳").json()[0]


def audit_row(client, device_id: int = 1):
    data = client.get("/api/到站审计").json()
    return next(x for x in data["rows"] if x["device_id"] == device_id)
