"""共享夹具：每个用例独立临时库 + TestClient，保证 status/local/再开/绑单互证互不串扰。"""
from __future__ import annotations

import importlib
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.TemporaryDirectory()
    db_path = Path(tmp.name) / "timeslew-test.db"
    monkeypatch.setenv("TIMESLEW_DB", str(db_path))

    # 配置在导入时读取环境变量；必须整包重装所有 app.*，否则未重装模块仍闭包引用上一个临时库
    for name in [m for m in list(sys.modules) if m == "app" or m.startswith("app.")]:
        sys.modules.pop(name, None)

    importlib.import_module("app.config")
    main = importlib.import_module("app.main")

    with TestClient(main.app) as c:
        c.db_path = db_path
        yield c

    tmp.cleanup()


@pytest.fixture()
def raw_conn(client):
    """直连测试库做旁读 / 半截脏状态预置。"""
    conn = sqlite3.connect(client.db_path)
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()
