import argparse
import logging

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from sme_sim_common import cli
from sme_sim_common.auth import LOGIN_STRINGS, TokenAuthMiddleware, TokenMaskFilter, login_lang, mask_token

TOKEN = "s3cret;tok en"
COOKIE = "sme_sim_token_80"  # TestClient's server is ("testserver", 80)


def make_app():
    async def index(request):
        return PlainTextResponse("index " + request.url.query)

    async def api(request):
        return JSONResponse({"ok": True})

    async def healthz(request):
        return JSONResponse({"status": "ok"})

    async def ws(websocket):
        await websocket.accept()
        await websocket.send_json({"hello": 1})
        await websocket.close()

    return Starlette(routes=[Route("/", index), Route("/api/x", api, methods=["GET", "POST"]),
                             Route("/healthz", healthz), WebSocketRoute("/ws", ws)])


@pytest.fixture
def client():
    return TestClient(TokenAuthMiddleware(make_app(), TOKEN))


def test_no_token_means_no_middleware(monkeypatch):
    monkeypatch.delenv("SME_SIM_TOKEN", raising=False)
    import uvicorn

    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(app))
    args = cli.add_common_args(argparse.ArgumentParser(), default_http_port=8090, app_name="sme-x-sim").parse_args(
        ["--no-browser"])
    assert args.token is None
    app = make_app()
    cli.run_web(app, args)
    assert calls == [app]
    with pytest.raises(ValueError):
        TokenAuthMiddleware(app, "")


def test_env_and_flag(monkeypatch):
    def parse(argv):
        return cli.add_common_args(argparse.ArgumentParser(), default_http_port=1, app_name="sme-x-sim").parse_args(argv)

    monkeypatch.setenv("SME_SIM_TOKEN", "from-env")
    assert parse([]).token == "from-env"
    assert parse(["--token", "flag"]).token == "flag"
    monkeypatch.setenv("SME_SIM_TOKEN", "")
    assert parse([]).token is None


def test_run_web_with_token(monkeypatch, capsys):
    import uvicorn

    calls, opened = [], []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(app))
    monkeypatch.setattr(cli.threading, "Timer", lambda d, fn: type("T", (), {"start": lambda self: fn()})())
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    p = cli.add_common_args(argparse.ArgumentParser(), default_http_port=8090, app_name="sme-x-sim")
    cli.run_web("APP", p.parse_args(["--token", "a b", "--host", "0.0.0.0"]))
    assert isinstance(calls[0], TokenAuthMiddleware) and calls[0].app == "APP"
    assert opened == ["http://127.0.0.1:8090/?token=a%20b"]
    out = capsys.readouterr()
    assert "a b" not in out.out and "token required" in out.out
    assert "not the simulator's other ports" in out.err and "no authentication" not in out.err
    assert any(isinstance(f, TokenMaskFilter) for f in logging.getLogger("uvicorn.access").filters)


def test_healthz_open(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_bearer(client):
    assert client.get("/api/x", headers={"Authorization": f"Bearer {TOKEN}"}).json() == {"ok": True}
    assert client.post("/api/x", headers={"Authorization": f"bearer {TOKEN}"}).status_code == 200
    r = client.get("/api/x", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401 and r.json()["error"] and r.headers["www-authenticate"] == "Bearer"
    r = client.get("/api/x")
    assert r.status_code == 401 and "detail" in r.json()


def test_query_token_sets_cookie_and_redirects(client):
    r = client.get("/", params={"a": "1", "token": TOKEN, "b": "2"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/?a=1&b=2"
    sc = r.headers["set-cookie"]
    assert sc.startswith(f"{COOKIE}=") and "HttpOnly" in sc and "SameSite=Strict" in sc and "Path=/" in sc
    # cookie now authenticates the API and the WebSocket
    assert client.get("/api/x").json() == {"ok": True}
    assert client.get("/?a=1").text == "index a=1"
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json() == {"hello": 1}
    with client.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
        assert ws.receive_json() == {"hello": 1}


def test_wrong_query_token(client):
    r = client.get("/", params={"token": "wrong"}, follow_redirects=False)
    assert r.status_code == 401 and "set-cookie" not in r.headers
    r = client.get("/?token=wrong", headers={"Accept": "text/html"})
    assert r.status_code == 401 and "Invalid token" in r.text


def test_browser_gets_login_page(client):
    r = client.get("/", headers={"Accept": "text/html,application/xhtml+xml"})
    assert r.status_code == 401 and r.headers["content-type"].startswith("text/html")
    assert '<form method="get" action="/">' in r.text and 'name="token"' in r.text
    assert client.get("/api/x", headers={"Accept": "application/json"}).headers["content-type"].startswith(
        "application/json")


def test_ws_rejected_without_token_or_cross_origin(client):
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws"):
            pass
    assert e.value.code == 1008
    client.get("/", params={"token": TOKEN}, follow_redirects=False)  # sets the cookie
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws", headers={"Origin": "http://evil.example"}):
            pass
    assert e.value.code == 1008
    with client.websocket_connect("/ws", headers={"Authorization": f"Bearer {TOKEN}"}) as ws:
        assert ws.receive_json() == {"hello": 1}


def test_ws_origin_not_checked_without_token():
    c = TestClient(make_app())
    with c.websocket_connect("/ws", headers={"Origin": "http://evil.example"}) as ws:
        assert ws.receive_json() == {"hello": 1}


def test_access_log_mask():
    assert mask_token("/?a=1&token=abc&b=2") == "/?a=1&token=***&b=2"
    assert mask_token("/?token=abc") == "/?token=***" and mask_token("/?mytoken=x") == "/?mytoken=x"
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:1", "GET", "/?token=abc", "1.1", 302), None)
    TokenMaskFilter().filter(rec)
    assert "abc" not in rec.getMessage() and "token=***" in rec.getMessage()


@pytest.mark.parametrize("header, want", [
    ("", "en"), ("fr-FR,fr;q=0.9", "en"), ("ja,en-US;q=0.9", "ja"), ("zh-CN,zh;q=0.9,en;q=0.8", "zh"),
    ("en;q=0.5, ja;q=0.8", "ja"), ("zh-TW;q=0, en", "en"), ("de, zh-Hans;q=0.3", "zh"), ("ja;q=bad, zh", "zh"),
])
def test_login_lang(header, want):
    assert login_lang(header) == want


def test_login_page_localized(client):
    assert LOGIN_STRINGS["en"].keys() == LOGIN_STRINGS["ja"].keys() == LOGIN_STRINGS["zh"].keys()
    r = client.get("/", headers={"Accept": "text/html", "Accept-Language": "ja,en;q=0.8"})
    assert r.status_code == 401 and '<html lang="ja">' in r.text and LOGIN_STRINGS["ja"]["title"] in r.text
    assert 'name="token"' in r.text and "Token required" not in r.text
    r = client.get("/?token=wrong", headers={"Accept": "text/html", "Accept-Language": "zh-CN"})
    assert r.status_code == 401 and '<html lang="zh-CN">' in r.text and LOGIN_STRINGS["zh"]["invalid"] in r.text
    r = client.get("/", headers={"Accept": "text/html"})
    assert '<html lang="en">' in r.text and "Token required" in r.text


def _redirect_app():
    async def any_path(request):
        return PlainTextResponse("ok")

    return Starlette(routes=[Route("/{p:path}", any_path)])


def test_redirect_non_ascii_path_is_reencoded():
    c = TestClient(TokenAuthMiddleware(_redirect_app(), "tok"))
    r = c.get("/テスト/x?token=tok", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/%E3%83%86%E3%82%B9%E3%83%88/x"


def test_redirect_keeps_encoded_question_mark_in_path():
    c = TestClient(TokenAuthMiddleware(_redirect_app(), "tok"))
    r = c.get("/a%3Fb/c?token=tok", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/a%3Fb/c"


def test_redirect_without_raw_path_quotes_decoded_path():
    seen = []

    async def send(msg):
        seen.append(msg)

    async def receive():
        return {"type": "http.request"}

    import asyncio

    scope = {"type": "http", "method": "GET", "path": "/a b/テ?x", "query_string": b"token=tok", "headers": []}
    asyncio.run(TokenAuthMiddleware(_redirect_app(), "tok")(scope, receive, send))
    loc = dict(seen[0]["headers"])[b"location"]
    assert loc == b"/a%20b/%E3%83%86%3Fx"


def test_redirect_keeps_other_query_params():
    c = TestClient(TokenAuthMiddleware(_redirect_app(), "tok"))
    r = c.get("/p/テ?a=1&token=tok&b=x%20y&c=%E3%83%86", follow_redirects=False)
    assert r.headers["location"] == "/p/%E3%83%86?a=1&b=x+y&c=%E3%83%86"


def test_bearer_non_ascii_token():  # #46
    app = TokenAuthMiddleware(make_app(), "tök")  # fresh client per call: a cookie from a 200 would be kept
    assert TestClient(app).get("/api/x", headers={"Authorization": "Bearer tök".encode("utf-8")}).status_code == 200
    assert TestClient(app).get("/api/x", headers={"Authorization": b"Bearer tok"}).status_code == 401
    assert TestClient(app).get("/api/x", headers={"Authorization": b"Bearer "}).status_code == 401
    # the test client re-encodes header bytes as UTF-8, so drive the raw ASGI scope for a latin-1 (non-UTF-8) header
    import asyncio
    sent = []

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "method": "GET", "path": "/api/x", "query_string": b"", "headers": [(b"authorization", b"Bearer t\xf6k")]}
    asyncio.run(app(scope, None, send))
    assert sent[0]["status"] == 401
