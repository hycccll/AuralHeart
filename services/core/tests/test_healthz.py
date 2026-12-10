"""/healthz 健康检查测试（TestClient 进程内调用，不绑定端口）。"""

from fastapi.testclient import TestClient

from app import __version__
from app.main import app


def test_healthz_ok() -> None:
    with TestClient(app) as client:
        resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_healthz_version_matches_package() -> None:
    with TestClient(app) as client:
        version = client.get("/healthz").json()["version"]
    assert version == __version__
    assert version  # 非空
