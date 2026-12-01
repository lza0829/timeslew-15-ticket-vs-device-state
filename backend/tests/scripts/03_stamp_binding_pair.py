#!/usr/bin/env python3
"""脚本三：写戳绑单对拍。

同一到站未收口夹具下验证：
  - 物理口径再开放行后写戳：绑新在途单，绝不仍绑已收口旧单；
  - 单行口径再开被挡后写戳：继续绑那张仍在途的旧单；
  - 收口/回滚后写戳：ticket_id 为空；
  - 跟新钟→stamp_ms=target；跟旧钟→stamp_ms=local。

用法：python -I tests/scripts/03_stamp_binding_pair.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import POLICY_PHYSICAL, POLICY_TICKET, Check, Harness  # noqa: E402


def main() -> int:
    chk = Check("写戳绑单对拍")
    with Harness() as h:
        h.preclean()

        # ---- 1) 跟新钟：戳=target，绑在途单 ----
        print("\n[1] 跟新钟基础绑单")
        h.set_follow("跟新钟")
        r = h.open_ticket()
        r.raise_for_status()
        tid = r.json()["id"]
        target = r.json()["target_ms"]
        s = h.stamp().json()
        chk.expect(s["ticket_id"] == tid, "戳绑当前在途单")
        chk.expect(s["stamp_ms"] == target, "跟新钟戳值=target")
        h.close(tid)

        # ---- 2) 跟旧钟：戳=local ----
        print("\n[2] 跟旧钟戳值取本地钟")
        h.set_follow("跟旧钟")
        r2 = h.open_ticket()
        r2.raise_for_status()
        tid2 = r2.json()["id"]
        local = h.device(1)["local_ms"]
        s2 = h.stamp().json()
        chk.expect(s2["ticket_id"] == tid2, "仍绑在途单")
        chk.expect(s2["stamp_ms"] == local, "跟旧钟戳值=local")
        h.close(tid2)

        # ---- 3) 物理口径再开后：戳绑新单，不绑旧单 ----
        print("\n[3] 物理口径再开 → 戳绑新单")
        h.set_policy(POLICY_PHYSICAL)
        h.set_follow("跟新钟")
        old_tid, _ = h.make_arrived_open()
        new_ticket = h.open_ticket()
        chk.expect_status(new_ticket, 200, "物理再开放行")
        new_tid = new_ticket.json()["id"]
        s3 = h.stamp().json()
        chk.expect(s3["ticket_id"] == new_tid, "再开后戳绑新单")
        chk.expect(s3["ticket_id"] != old_tid, "戳不绑已自动收口的旧单")
        all_stamps = h.get("/写戳").json()
        chk.expect(all(x["ticket_id"] != old_tid for x in all_stamps), "全库无戳指向已收口旧单")
        h.close(new_tid)

        # ---- 4) 单行口径再开挡：戳继续绑旧在途单 ----
        print("\n[4] 单行口径再开挡 → 戳仍绑旧单")
        h.set_policy(POLICY_TICKET)
        old_tid2, _ = h.make_arrived_open()
        blocked = h.open_ticket()
        chk.expect_status(blocked, 409, "单行口径再开挡住")
        s4 = h.stamp().json()
        chk.expect(s4["ticket_id"] == old_tid2, "挡住后戳仍绑那张在途旧单")

        # ---- 5) 对拍：3 与 4 绑单真源相反，落库可核 ----
        chk.expect(s3["ticket_id"] != s4["ticket_id"], "两口径戳绑单结论相反且可复核")
        h.close(old_tid2)

        # ---- 6) 收口/回滚后无在途单：戳不绑单 ----
        print("\n[5] 无在途单写戳不绑单")
        chk.expect(h.stamp().json()["ticket_id"] is None, "收口后写戳 ticket_id 为空")
        rt = h.open_ticket().json()["id"]
        h.rollback(rt)
        chk.expect(h.stamp().json()["ticket_id"] is None, "回滚后写戳 ticket_id 为空")

    return chk.finish()


if __name__ == "__main__":
    sys.exit(main())
