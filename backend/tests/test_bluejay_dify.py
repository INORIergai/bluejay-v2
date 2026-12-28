import json
import secrets
from contextlib import contextmanager

import httpx
import pytest
from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine, select

from app import bluejay as bj
from app import bluejay_accounts as ac
from app import bluejay_dify as di
from app.bluejay_catalog import CatalogAudit
from app.db.models import AgentProfile, User


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'sample.db'}")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(bj, "engine", engine)
    monkeypatch.setenv(
        "BLUEJAY_READONLY_QUERIES",
        json.dumps(
            {
                "t": {
                    "prices": {
                        "readonly": True,
                        "credential_env": "TEST_SERVICE",
                        "endpoint": "https://prices.invalid",
                    }
                }
            }
        ),
    )
    monkeypatch.setenv("TEST_SERVICE", secrets.token_urlsafe(20))
    with Session(engine) as db:
        for uid in ("admin", "u", "v"):
            db.add(
                User(
                    id=uid,
                    username=uid,
                    tenant_id="t",
                    department="QA",
                    role="admin" if uid == "admin" else "member",
                    password_hash="disabled",
                )
            )
        db.commit()
        admin = db.get(User, "admin")
        servers = [
            di.register(di.Registration(name=i, endpoint=f"https://{i}.invalid/v1"), admin, db)[
                "id"
            ]
            for i in ("one", "two")
        ]

        def app(i, **kw):
            body = di.Settings(
                name="供应商",
                server=servers[i],
                api_key=secrets.token_urlsafe(28),
                mode="Chatflow",
                **kw,
            )
            return di.save(body, user=admin, db=db)["agent_id"], body

        a, _ = app(0, audience=["*"])
        b, body = app(
            1, audience=["dept:QA"], operation="prices", scopes={"user:u": ["甲"], "user:v": ["乙"]}
        )
        yield db, admin, db.get(User, "u"), db.get(User, "v"), a, b, body
    engine.dispose()


def test_routing_scope_and_revoke(setup, monkeypatch):
    db, admin, u, v, a, b, body = setup
    assert {r["id"] for r in di.apps(u, db)} == {a, b}
    assert bj.dify_config("t", "u", a)[0] == "https://one.invalid/v1"
    url, _, _, _, scope, _, delegation = bj.dify_config("t", "u", b)
    assert url == "https://two.invalid/v1"
    ticket = bj.seal(scope, "download", "/files/report")
    for user, aid in [("u", a), ("v", b)]:
        with pytest.raises(HTTPException):
            bj.unseal(bj.dify_config("t", user, aid)[4], "download", ticket)
    monkeypatch.setattr(di, "parameters", lambda *_: [])
    sent = []

    def post(url, **kw):
        sent.append(kw["json"])
        return httpx.Response(
            200, json={"rows": [{"resource": "甲"}]}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(httpx, "post", post)
    auth = "Bearer " + delegation
    assert di.query(di.Query(operation="prices"), auth, db)["rows"] == [{"resource": "甲"}]
    with pytest.raises(HTTPException):
        di.query(di.Query(operation="prices", resource="乙"), auth, db)
    u.department = "HR"
    db.add(u)
    db.commit()
    with pytest.raises(HTTPException):
        di.query(di.Query(operation="prices"), auth, db)
    assert sent == [{"resources": ["甲"], "operation": "prices"}]
    assert {r["id"] for r in di.apps(u, db)} == {a}
    assert (
        len([r for r in db.exec(select(CatalogAudit)) if r.event.startswith("query-denied")]) == 2
    )
    di.save(body.model_copy(update={"enabled": False, "revision": 1}), b, admin, db)
    with pytest.raises(HTTPException):
        bj.dify_config("t", "v", b)


@pytest.mark.parametrize("setting, seconds", [
    ("", 3600), ("7200", 7200), ("2592000", 2592000), ("2592001", 3600),
    ("invalid", 3600), ("0", 3600), ("-1", 3600),
])
def test_conversation_lifetime_does_not_extend_file_tickets(setup, monkeypatch, setting, seconds):
    monkeypatch.setenv("BLUEJAY_DIFY_CONVERSATION_TTL", setting)
    monkeypatch.setattr(bj.time, "time", lambda: 1700000000)
    for kind in ("conversation", "upload", "download"):
        ticket = bj.seal("owner", kind, "value")
        expiry = json.loads(bj.decrypt_secret(ticket))[2]
        assert expiry == 1700000000 + (seconds if kind == "conversation" else 3600)
        with pytest.raises(HTTPException) as denied:
            bj.unseal("other", kind, ticket)
        assert denied.value.status_code == 403


def test_stream_usage_and_expiry(setup, monkeypatch):
    db, admin, u, v, a, b, body = setup
    monkeypatch.setattr(di, "parameters", lambda *_: [])
    sent = []

    @contextmanager
    def stream(method, url, **kw):
        sent.append(kw["json"])
        events = [
            {"event": "message", "conversation_id": "conversation", "answer": "结果"},
            {"event": "message_end", "metadata": {"usage": {"total_tokens": 31}}},
        ]
        yield httpx.Response(
            200,
            text="".join("data: " + json.dumps(e) + "\n" for e in events),
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx, "stream", stream)
    extra = {}
    req = bj.DifyInput(agent_id=a, query="供应商")
    assert "".join(bj.dify("t", "u", req, extra)) == "结果"
    req.conversation = extra["conversation"]
    list(bj.dify("t", "u", req, extra))
    assert sent[1]["conversation_id"] == "conversation"
    scope = bj.dify_config("t", "u", a)[4]
    req.conversation = bj.encrypt_secret(json.dumps([scope, "conversation", 1, "old"]))
    list(bj.dify("t", "u", req, extra))
    assert "notice" in extra and "conversation_id" not in sent[-1]
    assert ac.usage(db, "t", "u")["used_tokens"] == 93
    ac.visibility("u", ac.Visibility(hidden_agent_ids=[a]), admin, db)
    with pytest.raises(HTTPException):
        list(bj.dify("t", "u", req, extra))
    assert len(sent) == 3


def test_conflict_requires_explicit_resolution(setup):
    db, admin, u, v, a, b, body = setup
    old = bj.DifyBinding(
        tenant="t",
        agent_id=a,
        endpoint="https://old.invalid",
        encrypted=bj.encrypt_secret(secrets.token_urlsafe()),
    )
    db.add(old)
    db.commit()
    assert bj.dify_inventory(admin, db)["migration_issue"]
    with pytest.raises(HTTPException):
        bj.dify_config("t", "u", a)
    row = db.get(AgentProfile, a)
    row.status = "inactive"
    db.add(row)
    db.commit()
    with pytest.raises(HTTPException) as conflict:
        di.save(body.model_copy(update={"revision": 1}), a, admin, db)
    assert conflict.value.status_code == 409
    assert old.endpoint == "https://old.invalid"
    bj.resolve_dify_conflict(a, admin, db)
    assert db.get(AgentProfile, a).status == "inactive"
    with pytest.raises(HTTPException):
        bj.dify_config("t", "u", a)
    row.status = "active"
    db.add(row)
    db.commit()
    assert not bj.dify_inventory(admin, db)["migration_issue"]
    backup = db.exec(select(bj.DifyConflictBackup)).one()
    assert json.loads(bj.decrypt_secret(backup.encrypted))[0] == "https://old.invalid"
    assert db.get(AgentProfile, a).status == "active"


def test_regular_chat_and_stream_on_two_servers(setup):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from app.api.chat import chat_turn, list_chat_messages
    from app.core.agent_loop import AgentLoop
    from app.session.session_schema import ChatTurnRequest
    from app.db.models import Tenant

    db, admin, u, v, a, b, body = setup
    db.add(Tenant(id="t", name="plant"))
    db.commit()
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = {
                "user_input_form": [
                    {"select": {"variable": "vendor", "required": True, "options": ["甲", "乙"]}}
                ]
            }
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            hits.append((self.server.server_port, data))
            if data["query"].startswith("status-"):
                self.send_response(int(data["query"].split("-")[1]))
                self.end_headers()
                self.wfile.write(b"private upstream error")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in [
                {"event": "message", "conversation_id": "c1", "answer": "报价"},
                {"event": "message_file", "url": "/files/quote.txt"},
                {"event": "message_end", "metadata": {"usage": {"total_tokens": 7}}},
            ]:
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())

    servers = []
    try:
        for aid in [a, b]:
            srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            Thread(target=srv.serve_forever, daemon=True).start()
            servers.append(srv)
            row = db.get(bj.DifyApp, aid)
            row.endpoint = f"http://127.0.0.1:{srv.server_port}/v1"
            db.add(row)
        db.commit()
        assert di.form(b, u, db)[0]["required"]
        req = ChatTurnRequest(
            tenant_id="t",
            user_id="u",
            agent_id=b,
            message="供应商",
            client_turn_id="first",
            dify_inputs={"vendor": "甲"},
        )
        first = chat_turn(req, current_user=u, db=db)
        assert "报价" in first.reply and "/bluejay-file/" in first.reply
        req.session_id = first.session_id
        with pytest.raises(HTTPException):
            chat_turn(req, current_user=u, db=db)
        req.client_turn_id = "second"
        req.message = "所有"
        events = list(AgentLoop(db).handle_turn_stream(req))
        assert events[-1]["event"] == "complete"
        assert hits[1][1]["conversation_id"] == "c1"
        with pytest.raises(HTTPException) as err:
            list(bj.dify("t", "u", bj.DifyInput(agent_id=a, query="所有")))
        assert err.value.status_code == 422
        list(bj.dify("t", "u", bj.DifyInput(agent_id=a, query="所有", inputs={"vendor":"甲"})))
        assert [i[0] for i in hits] == [servers[1].server_port] * 2 + [servers[0].server_port]
        assert len(list_chat_messages(first.session_id, "t", u, db)) == 4
        for status, expected in [(400, "必填项"), (401, "鉴权"), (403, "授权"),
                                 (404, "新建会话"), (429, "限流"), (500, "避免重复提交")]:
            req.message = req.client_turn_id = f"status-{status}"
            before = len(hits)
            failed = chat_turn(req, current_user=u, db=db)
            assert failed.runtime_error_code == "DIFY_FAILED"
            assert expected in failed.reply and "private" not in failed.reply
            assert len(hits) == before + 1 and hits[-1][1]["conversation_id"] == "c1"
        u.department = "HR"
        db.add(u)
        db.commit()
        with pytest.raises(HTTPException):
            list_chat_messages(first.session_id, "t", u, db)
    finally:
        for srv in servers:
            srv.shutdown()
            srv.server_close()


def test_mcp_binds_single_run_and_rechecks_rights(setup, monkeypatch, tmp_path):
    from app import bluejay_adapter as adapter
    from app.bluejay_catalog import CatalogRun, CatalogApp

    db, admin, u, v, a, b, body = setup
    secret = secrets.token_urlsafe()
    monkeypatch.setenv("TEST_BROKER", secret)
    monkeypatch.setenv(
        "BLUEJAY_MANAGED_SERVICES",
        json.dumps(
            {
                "qa": {
                    "tenant": "t",
                    "workspace": "qa1",
                    "credential_env": "TEST_BROKER",
                    "dify_tools": {"review": b, "other": a},
                    "readonly_tools": ["review"],
                }
            }
        ),
    )
    app = CatalogApp(
        tenant="t",
        owner="admin",
        request_id="1",
        digest="d",
        name="review",
        space="qa",
        remote="mcp:review",
        state="ready",
        policy={"public": True, "audience": ["*"], "enabled": True},
        params={},
        tool="review",
    )
    run = CatalogRun(tenant="t", owner="u", app=app.id, version=1, department="QA")
    db.add_all([app, run])
    db.commit()
    payload = adapter.Grant(tenant="t", actor="u", space="qa1", scope="tools/list")

    def grant(body):
        return "Bearer " + adapter.grant(body, "Bearer " + secret, db)["token"]

    def rpc(auth, method, **args):
        return adapter.rpc({"jsonrpc": "2.0", "id": 1, "method": method, "params": args}, auth, db)[
            "result"
        ]

    token = grant(payload)
    assert [r["name"] for r in rpc(token, "tools/list")["tools"]] == ["review"]
    with pytest.raises(HTTPException):
        rpc(token, "tools/call", name="review", arguments={"query": "test"})
    payload = payload.model_copy(
        update={
            "scope": "tools/call",
            "run": run.id,
            "owner": "admin",
            "tool": "review",
            "app": "mcp:review",
        }
    )
    # Exercise the actual broker, JSON-RPC client, permission checks and SSE parser.
    import socket
    import time
    from threading import Thread
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse
    import uvicorn
    from bluejay_tls import provision
    from app import bluejay_catalog as catalog
    from app.db.database import get_session

    provision(tmp_path, "localhost")
    monkeypatch.setenv("BLUEJAY_INTERNAL_CA", str(tmp_path / "root.crt"))
    api = FastAPI()
    api.include_router(adapter.router)
    engine = db.get_bind()

    def sessions():
        with Session(engine) as local:
            yield local

    api.dependency_overrides[get_session] = sessions

    @api.get("/v1/parameters")
    def parameters():
        return {"user_input_form": []}

    @api.post("/v1/chat-messages")
    def answer(data: dict):
        assert data["query"] == "prices" and data["inputs"]["bluejay_delegate"]
        events = [{"event":"message","answer":"verified"},
                  {"event":"message_end","metadata":{"usage":{"total_tokens":4}}}]
        return StreamingResponse(("data: " + json.dumps(e) + chr(10)*2 for e in events),
                                 media_type="text/event-stream")

    sock = socket.socket()
    sock.bind(("127.0.0.1",0))
    origin = "https://localhost:" + str(sock.getsockname()[1])
    profile = {"broker":origin+"/adapter", "url":origin+"/adapter/mcp",
               "workspace":"qa1","credential_env":"TEST_BROKER"}
    server = uvicorn.Server(uvicorn.Config(api, log_level="error", lifespan="off",
                            ssl_certfile=str(tmp_path/"employee.crt"), ssl_keyfile=str(tmp_path/"employee.key")))
    thread = Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        row = db.get(bj.DifyApp,b)
        row.endpoint = origin+"/v1"
        run2 = CatalogRun(tenant="t", owner="u", app=app.id, version=1, department="QA")
        db.add_all([row,run2])
        db.commit()
        assert [t["name"] for t in catalog.discover(profile,u)] == ["review"]
        auth2 = catalog.bridge(profile,"delegate",u,scope="tools/call",tool="review",
                               app=app.remote,run=run2.id,owner=app.owner)
        result = catalog.execute_mcp_tool(catalog.connection(profile,auth2["token"]),
                                          {"query":"prices"},timeout_seconds=12,tool_name="review")
        assert "verified" in str(result)
    finally:
        server.should_exit = True
        thread.join(8)
        sock.close()
    auth = grant(payload)
    monkeypatch.setattr(bj, "dify", lambda t, uid, req: [req.agent_id])
    assert (
        rpc(auth, "tools/call", name="review", arguments={"query": "test"})["content"][0]["text"]
        == b
    )
    with pytest.raises(HTTPException):
        rpc(auth, "tools/call", name="review", arguments={"query": "test"})
    u.department = "HR"
    db.add(u)
    db.commit()
    with pytest.raises(HTTPException):
        rpc(token, "tools/list")


def test_legacy_update_cannot_replace_managed_binding(setup):
    db, admin, _, _, aid, _, _ = setup
    app = db.get(bj.DifyApp, aid)
    original = (app.endpoint, app.encrypted)
    db.add(bj.DifyBinding(tenant=admin.tenant_id, agent_id=aid,
                          endpoint=app.endpoint, encrypted=app.encrypted))
    db.commit()
    body = bj.DifySettings(endpoint="https://two.invalid/v1",
                           api_key=secrets.token_urlsafe(32), mode="Chatflow")
    with pytest.raises(HTTPException) as exc:
        bj.configure_dify(body, admin, db)
    assert exc.value.status_code == 409
    assert "受管应用" in exc.value.detail
    db.refresh(app)
    assert (app.endpoint, app.encrypted) == original

def test_bounded_fields_and_attachment_ownership(setup, monkeypatch):
    db, admin, u, v, a, b, body = setup
    fields = [{"variable":"n","type":"number","required":True},
              {"variable":"text","type":"paragraph","max_length":2},
              {"variable":"vendor","type":"select","options":["甲"]}]
    for values in ({},{"n":True},{"n":float("inf")},{"n":2,"vendor":"乙"},
                   {"n":2,"text":"123"},{"n":2,"extra":""}):
        with pytest.raises(HTTPException):
            di.validate_inputs(fields,values)
    di.validate_inputs(fields,{"n":0,"vendor":"甲"})
    scope = bj.dify_config("t","u",a)[4]
    def ticket(ref):
        return bj.Download(agent_id=a,ticket=bj.seal(scope,"download",ref))
    @contextmanager
    def stream(method, url, **kw):
        assert url == "https://one.invalid/files/a?x=2"
        yield httpx.Response(200,content=b"ok",request=httpx.Request(method,url))
    monkeypatch.setattr(httpx,"stream",stream)
    for ref in ("https://two.invalid/files/a","//one.invalid/files/a","/files/../files/a",
                "/files/%2e%2e/a","/files/%252F","/files/a#x"):
        with pytest.raises(HTTPException):
            bj.download(ticket(ref),u)
    monkeypatch.setenv("BLUEJAY_ATTACHMENT_GATEWAY_URL", "https://one.invalid")
    text = bj._answer_files("![report](/files/a?x=2)", a, scope)
    assert text.startswith("![report](/bluejay-gateway/") and "x=2" not in text
    image = bj.Download(agent_id=a, ticket=text.rsplit("/", 1)[1][:-1], gateway=True)
    assert bj.download(image,u).body == b"ok"
    with pytest.raises(HTTPException):
        bj.download(image,v)
    with pytest.raises(HTTPException):
        bj._answer_files("[x](https://two.invalid/files/a)", a, scope)
    monkeypatch.setenv("BLUEJAY_ATTACHMENT_GATEWAY_URL", "https://two.invalid")
    with pytest.raises(HTTPException):
        bj.download(image,u)
    good=ticket("/files/a?x=2")
    assert bj.download(good,u).body == b"ok"
    with pytest.raises(HTTPException):
        bj.download(good,v)
    with pytest.raises(HTTPException):
        bj.download(good.model_copy(update={"agent_id":b}),u)
    ac.visibility("u", ac.Visibility(hidden_agent_ids=[a]), admin, db)
    with pytest.raises(HTTPException):
        bj.download(good,u)


def test_internal_dify_origin_and_proxy(monkeypatch):
    monkeypatch.delenv("BLUEJAY_DIFY_HTTP_ORIGINS", raising=False)
    with pytest.raises(HTTPException):
        bj._validate_dify_endpoint("http://office:9090/v1")
    monkeypatch.setenv("BLUEJAY_DIFY_HTTP_ORIGINS", "http://office:9090")
    bj._validate_dify_endpoint("http://office:9090/v1")
    for value in ("http://office/v1", "http://office:9090@other/v1", "http://office.example:9090"):
        with pytest.raises(HTTPException):
            bj._validate_dify_endpoint(value)
    monkeypatch.setenv("BLUEJAY_DIFY_PROXY", "http://proxy:3128")
    assert di.dify_proxy() == "http://proxy:3128"
    monkeypatch.setenv("BLUEJAY_DIFY_PROXY", "invalid")
    with pytest.raises(HTTPException):
        di.dify_proxy()
