#!/usr/bin/env python3
"""脚本二：收口/再开交错 + 半截脏状态回滚 + 双人并发。

覆盖：
  - 人工收口与物理再开交错，结论唯一，在途单始终 ≤1；
  - 到站后失败回滚，状态/灯回到改前，再开结论回到放行；
  - 双人同时再开（物理口径）一成一挡，绝不两张在途单；
  - 单行口径双人并发再开两路皆挡。

用法：python -I tests/scripts/02_close_reopen_interleave.py
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import POLICY_PHYSICAL, POLICY_TICKET, Check, Harness  # noqa: E402


def main() -> int:
    chk = Check("收口再开交错·回滚·并发")
    with Harness() as h:
        h.preclean()

        # ---- 1) 收口 / 再开交错 ----
        print("\n[1] 人工收口与物理再开交错")
        h.set_policy(POLICY_PHYSICAL)
        tid, _ = h.make_arrived_open()
        outcomes = {}

        def do_close():
            outcomes["close"] = h.close(tid).status_code

        def do_reopen():
            outcomes["reopen"] = h.open_ticket().status_code

        t1 = threading.Thread(target=do_close)
        t2 = threading.Thread(target=do_reopen)
        t1.start(); t2.start(); t1.join(); t2.join()
        chk.expect(outcomes["close"] in (200, 409), f"收口回执合法 {outcomes.get('close')}")
        chk.expect(outcomes["reopen"] in (200, 409), f"再开回执合法 {outcomes.get('reopen')}")
        chk.expect(len(h.open_count()) <= 1, "交错后在途单 ≤1，无双花")
        for t in h.open_count():
            h.close(t["id"])

        # ---- 2) 到站后失败回滚，结论回到改前 ----
        print("\n[2] 到站未收口 → 失败回滚")
        tid2, _ = h.make_arrived_open()
        chk.expect(h.device(1)["sync_state"] == "校时中", "回滚前灯=校时中")
        rb = h.rollback(tid2)
        chk.expect_status(rb, 200, "回滚成功")
        chk.expect(h.device(1)["sync_state"] == "空闲", "回滚后灯纠回空闲")
        chk.expect(h.open_count() == [], "回滚后无在途单")
        audit = h.audit(1)
        chk.expect(audit["active_decision"] == "放行", "再开结论回到改前（无单可挡=放行）")

        # ---- 3) 物理口径双人同时再开：一成一挡 ----
        print("\n[3] 物理口径双人并发再开")
        h.set_policy(POLICY_PHYSICAL)
        tid3, _ = h.make_arrived_open()
        results = []
        lock = threading.Lock()

        def worker_reopen():
            r = h.open_ticket()
            with lock:
                results.append(r.status_code)

        ts = [threading.Thread(target=worker_reopen) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        chk.expect(sorted(results) == [200, 409], f"并发再开一成一挡 {sorted(results)}")
        chk.expect(len(h.open_count()) == 1, "并发后在途单唯一")
        old = next(x for x in h.get("/校时单").json() if x["id"] == tid3)
        chk.expect(old["status"] == "已收口", "旧单自动收口，无半截状态")
        for t in h.open_count():
            h.close(t["id"])

        # ---- 4) 单行口径双人并发：两路皆挡 ----
        print("\n[4] 单行口径双人并发再开")
        h.set_policy(POLICY_TICKET)
        tid4, _ = h.make_arrived_open()
        results2 = []

        def worker_blocked():
            r = h.open_ticket()
            with lock:
                results2.append(r.status_code)

        ts = [threading.Thread(target=worker_blocked) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        chk.expect(results2 == [409, 409], f"单行口径两路皆挡 {results2}")
        chk.expect(len(h.open_count()) == 1, "挡住后在途单仍唯一")
        still = next(x for x in h.get("/校时单").json() if x["id"] == tid4)
        chk.expect(still["status"] == "在途", "旧单保持在途")

    return chk.finish()


if __name__ == "__main__":
    sys.exit(main())
