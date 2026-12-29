"""Exercise the browser trust boundary without opening a listening socket."""

import sys

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from finance_research_agent.folio import server
from finance_research_agent.folio.server import create_app
from finance_research_agent.folio.workbench import Workbench

HOST = "127.0.0.1:8765"
ORIGIN = f"http://{HOST}"
POST = {"origin": ORIGIN, "x-folio-request": "1"}


@pytest.fixture()
def desk(tmp_path):
    return Workbench.open(tmp_path / "private")


@pytest.fixture()
def client(tmp_path, desk):
    assets = tmp_path / "dist"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("<title>Local test</title>")
    (assets / "assets" / "client.js").write_text("export {}")
    (assets / "folio.svg").write_text("<svg/>")
    (assets / "extra.txt").write_text("unrelated file")
    app = create_app(desk, assets=assets, port=8765)
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 3210)) as browser:
        yield browser


def test_serve_only_built_client_paths_after_bootstrap(client):
    assert client.get("/assets/client.js").status_code == 403
    assert client.get("/").is_success
    assert client.get("/assets/client.js").is_success
    assert client.get("/folio.svg").is_success
    assert client.get("/extra.txt").status_code == 404
    assert client.get("/index.html").status_code == 404


def test_startup_checks_assets_port_storage_and_loopback(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kw: calls.append(kw))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["folio"])
    with pytest.raises(SystemExit, match="2"):
        server.main()
    assets = tmp_path / "web/dist"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("fixture")
    for options in (["--port", "80"], ["--data-dir", "web/dist/assets/private"]):
        monkeypatch.setattr(sys, "argv", ["folio", *options])
        with pytest.raises(SystemExit, match="2"):
            server.main()
    assert not (assets / "assets/private").exists()
    assert not (tmp_path / "local-data").exists()
    monkeypatch.setattr(sys, "argv", ["folio", "--port", "9001"])
    server.main()
    assert len(calls) == 1 and calls[0]["host"] == "127.0.0.1"
    assert calls[0]["port"] == 9001 and not calls[0]["proxy_headers"]
    (tmp_path / "local-data/folio").chmod(0o755)
    with pytest.raises(SystemExit, match="2"):
        server.main()
    assert len(calls) == 1


def test_same_origin_session_confirm_and_recover(client, desk):
    assert client.get("/api/frame").status_code == 403
    assert client.get("/").is_success
    frame = client.get("/api/frame").json()
    ticket = {"expected_version": frame["account"]["version"], "side": "SELL", "quantity": 2}
    review = client.post("/api/preview", json=ticket, headers=POST)
    assert review.is_success
    assert review.json()["total"] == "203.00"
    assert desk.frame().cursor == frame["cursor"]
    confirmation = {"decision": "CONFIRM", "command_id": review.json()["command_id"]}
    result = client.post("/api/confirm", json=confirmation, headers=POST)
    assert result.json()["state"]["shares"] == 4
    assert client.get(f"/api/receipts/{confirmation['command_id']}").json() == result.json()


def test_socket_is_push_only(client, desk):
    client.get("/")
    before = desk.frame()
    with client.websocket_connect(f"ws://{HOST}/api/updates", headers={"origin": ORIGIN}) as socket:
        assert socket.receive_json()["cursor"] == before.cursor
        socket.send_json({"action": "SELL", "quantity": 6})
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    assert desk.frame() == before


def test_origin_host_and_session_apply_to_reads_writes_and_websocket(client, desk):
    endpoint = f"ws://{HOST}/api/updates"
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(endpoint, headers={"origin": ORIGIN}),
    ):
        pytest.fail("anonymous stream")
    assert client.get("/", headers={"host": "elsewhere.test"}).status_code == 403
    assert client.get("/", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    index = client.get("/")
    assert "HttpOnly" in index.headers["set-cookie"]
    assert "frame-ancestors 'none'" in index.headers["content-security-policy"]
    outside = "https://elsewhere.test"
    for headers in ({"origin": outside}, {"host": "elsewhere.test"}, {"cookie": "bad=1"}):
        assert client.get("/api/frame", headers=headers).status_code == 403
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(endpoint, headers={"origin": ORIGIN, **headers}),
        ):
            pytest.fail("untrusted stream")
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(endpoint):
        pytest.fail("missing socket origin")
    original = desk.frame()
    for headers in ({}, {"origin": ORIGIN}, {"x-folio-request": "1"}, {**POST, "origin": outside}):
        assert client.post("/api/advance", headers=headers, json={}).status_code == 403
    assert client.post("/api/confirm", headers=POST, json={"x": "x" * 2050}).status_code == 413
    assert client.get("/openapi.json").status_code == 404
    assert desk.frame() == original


def test_unknown_fields_invalid_quantities_and_unreviewed_orders_fail_closed(client, desk):
    client.get("/")
    before = desk.frame()
    ticket = {
        "side": "BUY",
        "expected_version": before.account.version,
        "quantity": 4,
        "stop": "95",
    }
    for edit in (
        {"quantity": 0},
        {"quantity": 1.5},
        {"quantity": True},
        {"stop": 95},
        {"stop": "0"},
        {"stop": None},
        {"stop": "1e1"},
        {"side": "SELL"},
        {"actor": "human"},
        {"price": "3.00"},
        {"quote": {}},
        {"side": "WATCH"},
        {"expected_version": "2"},
    ):
        assert client.post("/api/preview", headers=POST, json=ticket | edit).status_code == 422
    key = client.post("/api/preview", headers=POST, json=ticket).json()["command_id"]
    for edit in ({}, {"decision": False}, {"decision": "CONFIRM", "quantity": 1}):
        response = client.post("/api/confirm", headers=POST, json={"command_id": key} | edit)
        assert response.status_code == 422
    unknown = {"command_id": "order-" + "1" * 32, "decision": "CONFIRM"}
    assert client.post("/api/confirm", headers=POST, json=unknown).status_code == 409
    assert client.get("/api/receipts/missing").status_code == 404
    assert client.get("/api/frame?at=0").status_code == 422
    assert client.get("/api/frame?at=256").status_code == 404
    assert desk.frame() == before


def test_advancing_freezes_history_and_invalidates_review(client):
    client.get("/")
    before = client.get("/api/frame").json()
    version = before["account"]["version"]
    ticket = {"side": "SELL", "quantity": 1, "expected_version": version}
    key = client.post("/api/preview", headers=POST, json=ticket).json()["command_id"]
    advance = {"expected_version": version, "command_id": "step-" + "2" * 32}
    assert client.post("/api/advance", headers=POST, json=advance).json()["kind"] == "MARK"
    confirmation = {"command_id": key, "decision": "CONFIRM"}
    stale = client.post("/api/confirm", headers=POST, json=confirmation)
    assert stale.status_code == 409 and stale.json()["detail"] == "STALE_VERSION"
    now = client.get("/api/frame").json()
    assert now["cursor"] == before["cursor"] + 1 and now["account"]["shares"] == 6
    frozen = client.get(f"/api/frame?at={before['cursor']}").json()
    assert frozen == {**before, "historical": True, "next_step": None}


def test_private_storage_errors_are_redacted_and_fail_closed(client, desk):
    client.get("/")
    desk.book.path.chmod(0o644)
    response = client.get("/api/frame")
    assert response.status_code == 503
    assert response.json() == {"detail": "JOURNAL_UNAVAILABLE"}
    with client.websocket_connect(f"ws://{HOST}/api/updates", headers={"origin": ORIGIN}) as socket:
        with pytest.raises(WebSocketDisconnect) as close:
            socket.receive_json()
        assert close.value.code == 1011
