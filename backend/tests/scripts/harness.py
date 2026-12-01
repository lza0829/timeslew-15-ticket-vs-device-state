"""三脚本共享 harness。

两种运行方式：
  1) 默认：进程内起 ASGI + 独立临时库，不碰任何真实数据，跑完即焚；
  2) TIMESLEW_BASE_URL=http://127.0.0.1:12400：打活服务，仅用 API 造夹具/清理。

所有入口都只经 HTTP 触达，保证脚本验证的就是真实路由行为。
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]  # tests/scripts -> tests -> backend


def _bootstrap_path() -> None:
    """python -I 下自举：补 backend 目录与当前解释器可见的 site-packages。"""
    candidates = [BACKEND_DIR]
    # 同名 venv/.venv 的 site-packages（-I 不会自动加载）
    for venv in (BACKEND_DIR / ".venv", BACKEND_DIR.parent / ".venv"):
        sp = venv / "lib"
        if sp.exists():
            for child in sp.iterdir():
                site_pkg = child / "site-packages"
                if site_pkg.exists():
                    candidates.append(site_pkg)
    for c in candidates:
        p = str(c)
        if p not in sys.path:
            sys.path.insert(0, p)


_bootstrap_path()

import asyncio  # noqa: E402
import httpx  # noqa: E402  必须在自举 site-packages 之后导入

POLICY_TICKET = "单行在途"
POLICY_PHYSICAL = "听物理到站"


class SyncASGITransport(httpx.BaseTransport):
    """把 ASGI 应用包成同步 transport（httpx 0.29 的 ASGITransport 仅异步）。"""

    def __init__(self, app):
        self.app = app

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        status_code = None
        headers = None
        body_chunks = []

        async def receive():
            return {"type": "http.request", "body": request.content or b"", "more_body": False}

        async def send(message):
            nonlocal status_code, headers
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = [(k.decode(), v.decode()) for k, v in message.get("headers", [])]
            elif message["type"] == "http.response.body":
                body_chunks.append(message.get("body", b""))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": request.method,
            "scheme": "http",
            "path": request.url.path,
            "raw_path": request.url.raw_path,
            "query_string": request.url.query.decode().encode(),
            "headers": [(k.lower().encode(), v.encode()) for k, v in request.headers.items()],
            "client": ("127.0.0.1", 0),
            "server": ("timeslew-inproc", 80),
        }
        asyncio.run(self.app(scope, receive, send))
        return httpx.Response(
            status_code or 500,
            headers=headers or [],
            content=b"".join(body_chunks),
            request=request,
        )


class Harness:
    def __init__(self):
        self.base_url = os.environ.get("TIMESLEW_BASE_URL")
        self._tmp = None
        self._client = None

    def __enter__(self):
        if self.base_url:
            self._client = httpx.Client(base_url=self.base_url.rstrip("/"), timeout=30)
            self.live = True
        else:
            self._tmp = tempfile.TemporaryDirectory()
            os.environ["TIMESLEW_DB"] = str(Path(self._tmp.name) / "script.db")
            for name in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
                sys.modules.pop(name, None)
            importlib.import_module("app.config")
            main = importlib.import_module("app.main")
            transport = SyncASGITransport(main.app)
            self._client = httpx.Client(transport=transport, base_url="http://timeslew-inproc", timeout=30)
            self.live = False
        return self

    def __exit__(self, *exc):
        self._client.close()
        if self._tmp:
            self._tmp.cleanup()

    # ---- 基础 HTTP ----
    def call(self, method, path, **kw):
        return self._client.request(method, f"/api{path}", **kw)

    def get(self, path):
        return self.call("GET", path)

    def post(self, path, json=None):
        return self.call("POST", path, json=json)

    def patch(self, path, json=None):
        return self.call("PATCH", path, json=json)

    # ---- 领域操作 ----
    def set_policy(self, policy):
        r = self.patch("/钟规", json={"reopen_policy": policy})
        r.raise_for_status()
        assert r.json()["reopen_policy"] == policy

    def set_follow(self, follow):
        r = self.patch("/钟规", json={"stamp_follow": follow})
        r.raise_for_status()

    def device(self, device_id=1):
        return self.get(f"/设备/{device_id}").json()

    def open_ticket(self, device_id=1, source_id=2, mode="缓变"):
        return self.post("/校时单", json={"device_id": device_id, "source_id": source_id, "mode": mode})

    def close(self, tid):
        return self.post(f"/校时单/{tid}/收口")

    def rollback(self, tid):
        return self.post(f"/校时单/{tid}/失败回滚")

    def open_count(self, device_id=1):
        rows = self.get("/校时单").json()
        return [x for x in rows if x["device_id"] == device_id and x["status"] == "在途"]

    def audit(self, device_id=1):
        data = self.get("/到站审计").json()
        return next(x for x in data["rows"] if x["device_id"] == device_id)

    def stamp(self, device_id=1):
        return self.post("/写戳", json={"device_id": device_id, "payload": "脚本对拍"})

    def latest_stamp(self):
        return self.get("/写戳").json()[0]

    def make_arrived_open(self, device_id=1, source_id=2):
        """到站未收口夹具：开单 → 把 local 钉到 target（source 用 offset=40 保证非零缺口）。"""
        r = self.open_ticket(device_id, source_id)
        r.raise_for_status()
        tid = r.json()["id"]
        target = r.json()["target_ms"]
        # 经设备 PATCH 把 local 拧到 target，模拟缓变到站但人工未收口
        pr = self.patch(f"/设备/{device_id}", json={"local_ms": target})
        pr.raise_for_status()
        assert self.device(device_id)["local_ms"] == target
        return tid, target

    def preclean(self, device_id=1):
        """活服务模式：清掉在途单，保证夹具从零开始。"""
        for t in self.open_count(device_id):
            self.close(t["id"])


class Check:
    def __init__(self, name):
        self.name = name
        self.failed = []
        self.passed = 0

    def expect(self, cond, label):
        if cond:
            self.passed += 1
            print(f"  ✓ {label}")
        else:
            self.failed.append(label)
            print(f"  ✗ {label}")

    def expect_status(self, resp, expected, label):
        self.expect(resp.status_code == expected,
                    f"{label}（期望 {expected}，实得 {resp.status_code} {resp.text[:80]}）")

    def finish(self):
        total = self.passed + len(self.failed)
        print(f"\n[{self.name}] {self.passed}/{total} 通过")
        if self.failed:
            print("失败项：")
            for f in self.failed:
                print(f"  - {f}")
            return 1
        print("全部通过")
        return 0
