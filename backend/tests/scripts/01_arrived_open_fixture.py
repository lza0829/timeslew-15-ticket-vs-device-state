#!/usr/bin/env python3
"""脚本一：到站未收口夹具 + 放行口径分叉断言。

制造 local==target 且校时单 status='在途' 的同一夹具，验证两侧回执相反：
  - 听物理到站口径：再开必须成功（旧单自动收口、新单在途，在途单始终 ≤1）；
  - 单行在途口径：再开必须失败（409），旧单原样在途。

用法：
  python -I tests/scripts/01_arrived_open_fixture.py
  TIMESLEW_BASE_URL=http://127.0.0.1:12400 python -I tests/scripts/01_arrived_open_fixture.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import POLICY_PHYSICAL, POLICY_TICKET, Check, Harness  # noqa: E402


def main() -> int:
    chk = Check("到站未收口·放行口径分叉")
    with Harness() as h:
        h.preclean()

        # ---- 臂 1：听物理到站，再开必须放行 ----
        print("\n[臂1] 听物理到站口径")
        h.set_policy(POLICY_PHYSICAL)
        old_tid, target = h.make_arrived_open()
        chk.expect(h.device(1)["local_ms"] == target, "拧到 local==target（物理到站）")
        audit = h.audit(1)
        chk.expect(audit["arrived"] is True, "审计判定 arrived=True")
        chk.expect(audit["arrived_open_gap"] is True, "审计标红到站未收口缺口")
        chk.expect(audit["decision"][POLICY_PHYSICAL] == "放行", "物理口径结论=放行")
        chk.expect(audit["decision"][POLICY_TICKET] == "挡住", "单行口径结论=挡住（同屏并存）")

        reopen = h.open_ticket()
        chk.expect_status(reopen, 200, "物理口径再开成功")
        new_tid = reopen.json()["id"]
        chk.expect(new_tid != old_tid, "返回新在途单")
        chk.expect(len(h.open_count()) == 1, "再开后在途单仍唯一（无双花）")
        tickets = h.get("/校时单").json()
        old = next(x for x in tickets if x["id"] == old_tid)
        chk.expect(old["status"] == "已收口", "旧单已自动收口")
        chk.expect("物理到站自动收口" in (old["detail"] or ""), "旧单留自动收口审计痕迹")
        h.close(new_tid)

        # ---- 臂 2：单行在途，同夹具再开必须挡住 ----
        print("\n[臂2] 单行在途口径（同夹具）")
        h.set_policy(POLICY_TICKET)
        old_tid2, target2 = h.make_arrived_open()
        chk.expect(h.device(1)["local_ms"] == target2, "再次构造 local==target 且单在途")
        audit2 = h.audit(1)
        chk.expect(audit2["active_decision"] == "挡住", "单行口径 active_decision=挡住")

        blocked = h.open_ticket()
        chk.expect_status(blocked, 409, "单行口径再开被挡")
        chk.expect(len(h.open_count()) == 1, "挡住后在途单仍唯一")
        tickets2 = h.get("/校时单").json()
        still = next(x for x in tickets2 if x["id"] == old_tid2)
        chk.expect(still["status"] == "在途", "旧单未被偷偷收口（真源不混用）")

        # ---- 不变项：两臂回执相反 ----
        chk.expect(reopen.status_code != blocked.status_code, "两臂再开回执相反（200 vs 409）")

    return chk.finish()


if __name__ == "__main__":
    sys.exit(main())
