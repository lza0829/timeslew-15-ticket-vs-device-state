from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import row_to_dict

router = APIRouter(tags=["到站审计"])

POLICY_TICKET = "单行在途"
POLICY_PHYSICAL = "听物理到站"


@router.get("/到站审计")
def arrival_audit():
    """同一夹具（local==target 且单仍在途）下，把两口径放行结论同屏钉出来复核。

    放行真源只有一个：
      - 听物理到站：local==target 即放行（自动收口旧单再开）；
      - 单行在途：只要 status='在途' 就挡，与物理是否到站无关。
    任何混口径的「灯绿单仍挡 / 单挡灯却放行」都在这里暴露。
    """
    with db() as conn:
        rules = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()
        policy = rules["reopen_policy"] if rules else POLICY_TICKET
        devices = conn.execute("SELECT * FROM devices ORDER BY id").fetchall()
        out = []
        for d in devices:
            open_ticket = conn.execute(
                "SELECT * FROM sync_tickets WHERE device_id=? AND status='在途' ORDER BY id DESC LIMIT 1",
                (d["id"],),
            ).fetchone()
            item = {
                "device_id": d["id"],
                "device_name": d["name"],
                "local_ms": d["local_ms"],
                "sync_state": d["sync_state"],
                "open_ticket_id": open_ticket["id"] if open_ticket else None,
                "ticket_status": open_ticket["status"] if open_ticket else None,
                "target_ms": open_ticket["target_ms"] if open_ticket else None,
                "gap_ms": (open_ticket["target_ms"] - d["local_ms"]) if open_ticket else None,
                "arrived": bool(open_ticket and d["local_ms"] == open_ticket["target_ms"]),
                "active_policy": policy,
            }
            arrived = item["arrived"]
            # 两个口径各自独立给结论，便于对拍，不随当前开关漂移
            item["decision"] = {
                POLICY_PHYSICAL: "放行" if arrived else "挡住",
                POLICY_TICKET: "挡住" if open_ticket else "放行",
            }
            # 当前生效口径的最终再开结论（与 /校时单 POST 同一真源）
            if not open_ticket:
                item["active_decision"] = "放行"
            elif policy == POLICY_PHYSICAL:
                item["active_decision"] = "放行" if arrived else "挡住"
            else:
                item["active_decision"] = "挡住"
            # 灯/单一致性：单仍在途时灯必须是校时中，不允许绿；到站未收口是待处理缺口而非已收口
            item["light_consistent"] = (
                (d["sync_state"] == "校时中") if open_ticket else (d["sync_state"] == "空闲")
            )
            item["arrived_open_gap"] = bool(open_ticket and arrived)
            out.append(item)
        return {"active_policy": policy, "rows": out}
