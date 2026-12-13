import os, json, threading, secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.path == "/files/test"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"demo-file")

    def do_POST(self):
        if self.path.endswith("/files/upload"):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"id":"test-file"}')
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "text/event-stream"
            if body.get("stream") or self.path.endswith("chat-messages")
            else "application/json",
        )
        self.end_headers()
        if self.path.endswith("workflows/run"):
            self.wfile.write(
                b'data: {"event":"workflow_finished","data":{"status":"succeeded","outputs":{"summary":"DIFY_OK"}}}\n\n'
            )
            return
        if body.get("files"):
            assert body["files"][0]["upload_file_id"] == "test-file"
            self.wfile.write(b'data: {"event":"message_file","url":"/files/test"}\n\n')
        if self.path.endswith(("chat-messages", "completion-messages")):
            self.wfile.write(
                b'data: {"event":"message","answer":"DIFY_OK"}\n\ndata: {"event":"message_end"}\n\n'
            )
            return
        msg = {"role": "assistant", "content": "BLUEJAY_OK"}
        tools = [t["function"]["name"] for t in body.get("tools", [])]

        if "TurnPlanner" in str(body["messages"]):
            msg["content"] = json.dumps(
                {
                    "decision": "answer_only",
                    "confidence": 1,
                    "user_intent": "hello",
                    "task_frames": [
                        {
                            "kind": "conversation",
                            "decision": "answer_only",
                            "user_intent": "hello",
                            "requirements": ["hello"],
                        }
                    ],
                }
            )
        elif "mcp__staffdeck__bluejay_dify" in tools and not any(
            m["role"] == "tool" for m in body["messages"]
        ):
            msg = dict(
                role="assistant",
                tool_calls=[
                    dict(
                        index=0,
                        id="call_dify",
                        type="function",
                        function=dict(
                            name="mcp__staffdeck__bluejay_dify", arguments='{"query":"test"}'
                        ),
                    )
                ],
            )
        elif "DIFY_OK" in str(body["messages"]):
            msg["content"] = "BLUEJAY_OK DIFY_OK"
        if getattr(self.server, "export_mode", False) and msg.get("tool_calls"):
            msg["tool_calls"][0]["function"] = {
                "name": "mcp__staffdeck__bluejay_export",
                "arguments": json.dumps(dict(operation="write", name="test.txt", content="hello")),
            }
        data = dict(
            id="cmpl-1",
            created=1,
            model="local",
            object="chat.completion",
            choices=[
                dict(
                    index=0,
                    message=msg,
                    finish_reason="tool_calls" if "tool_calls" in msg else "stop",
                )
            ],
            usage=dict(prompt_tokens=4, completion_tokens=2, total_tokens=6),
        )
        if body.get("stream"):
            data.update(
                object="chat.completion.chunk",
                choices=[
                    dict(
                        index=0,
                        delta=msg,
                        finish_reason="tool_calls" if "tool_calls" in msg else "stop",
                    )
                ],
            )
            self.wfile.write(("data: " + json.dumps(data) + "\n\ndata: [DONE]\n\n").encode())
        else:
            self.wfile.write(json.dumps(data).encode())


server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = "http://127.0.0.1:" + str(server.server_port) + "/v1"
from pathlib import Path
import tempfile, time

temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
root = Path(temp.name).resolve()
for folder in ("data", "workspace", "export", "official"):
    (root / folder).mkdir()
os.environ.update(
    ULTRARAG_DATA_DIR=str(root / "data"),
    DATABASE_URL="sqlite:///" + str(root / "data" / "skill_agent_loop.db"),
    APP_SECRET=secrets.token_urlsafe(48),
    STAFFDECK_INITIAL_ADMIN_PASSWORD=secrets.token_urlsafe(22),
    BLUEJAY_EXPORT_ROOT=str(root / "export"),
    BLUEJAY_SKILLS=str(root / "official"),
    BLUEJAY_WORKSPACE_ROOT=str(root / "workspace"),
    HARNESS_V3_FALLBACK_TO_V2="false",
)
from staffdeck_harness.distribution.bootstrap import configure_environment

configure_environment()
from single_port_app import app
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from app.db.database import engine
from app.db.models import AgentProfile, ModelConfig
from app.security.encryption import encrypt_secret

initial_password = os.environ["STAFFDECK_INITIAL_ADMIN_PASSWORD"]
with TestClient(app) as c:
    print("home", c.get("/").status_code)
    r = c.post(
        "/api/auth/login",
        json=dict(
            username="admin",
            tenant_id="tenant_demo",
            password=initial_password,
        ),
    )
    print("login", r.status_code)
    headers = {"Authorization": "Bearer " + r.json()["token"]}
    print("exports", c.get("/api/bluejay/exports", headers=headers).status_code)
    assert c.put(
        "/api/bluejay/dify", headers=headers, json=dict(endpoint=url, api_key=secrets.token_hex(16))
    ).is_success
    assert "DIFY_OK" in c.post("/api/bluejay/dify", headers=headers, json=dict(query="test")).text
    for mode in ("Workflow", "Completion", "Chatbot", "Agent", "Chatflow"):
        assert c.put(
            "/api/bluejay/dify",
            headers=headers,
            json=dict(endpoint=url, mode=mode, api_key=secrets.token_hex(16)),
        ).is_success
        assert (
            "DIFY_OK" in c.post("/api/bluejay/dify", headers=headers, json=dict(query="test")).text
        )
    print("Dify Chatflow, Chatbot, Workflow, Agent, Completion OK")
    from app.db.models import GeneralSkill, User
    from app.security.auth import hash_password

    member_password = secrets.token_urlsafe(24)
    with Session(engine) as db:
        db.add(
            User(
                username="member",
                tenant_id="tenant_demo",
                password_hash=hash_password(member_password),
            )
        )
        db.commit()
    member = c.post(
        "/api/auth/login",
        json=dict(username="member", tenant_id="tenant_demo", password=member_password),
    )
    other = {"Authorization": "Bearer " + member.json()["token"]}
    for auth in [headers, other]:
        roster = c.get("/api/chat/agents?tenant_id=tenant_demo", headers=auth)
        print("roster", roster.status_code, [x["name"] for x in roster.json()])
        assert "bluejay-workspace" in [x["id"] for x in roster.json()]
    assert (
        c.post(
            "/api/bluejay/hr",
            headers=other,
            json={"employees": [{"username": "x", "display_name": "X"}]},
        ).status_code
        == 403
    )
    batch = {"employees": [{"username": "hr01", "display_name": "小蓝"}]}
    assert c.post("/api/bluejay/hr", headers=headers, json=batch).json()["added"] == ["hr01"]
    batch["confirm"] = True
    assert c.post("/api/bluejay/hr", headers=headers, json=batch).json()["added"] == ["hr01"]
    assert c.post("/api/bluejay/hr", headers=headers, json=batch).json()["skipped"] == ["hr01"]
    assert (
        c.post(
            "/api/bluejay/sso/complete", json={"code": "invalid", "state": "invalid"}
        ).status_code
        == 401
    )
    skill_url = "/api/bluejay/skills"
    draft = c.post(skill_url, headers=other, json=dict(name="总结", body="总结文本", tags=["办公"]))
    assert draft.is_success, draft.text
    assert all(row["status"] == "official" for row in c.get(skill_url, headers=headers).json())
    review_url = skill_url + "/" + draft.json()["id"]
    assert c.post(review_url + "/submit", headers=other).is_success
    assert c.post(review_url + "/approve", headers=other).status_code == 403
    assert c.post(review_url + "/approve", headers=headers).is_success
    assert any(
        row["id"] == draft.json()["id"] and row["status"] == "public"
        for row in c.get(skill_url, headers=other).json()
    )
    print("HR preview, duplicate import, invalid SSO, private skill and review OK")
    file = c.post(
        "/api/bluejay/dify/upload",
        headers=other,
        files={"file": ("test.txt", b"test", "text/plain")},
    )
    assert file.is_success, file.text
    output = c.post("/api/bluejay/dify", headers=other, json={"query": "test", **file.json()})
    ticket = json.loads(output.text.splitlines()[-1])["files"][0]
    assert (
        c.post("/api/bluejay/dify/download", headers=other, json={"ticket": ticket}).content
        == b"demo-file"
    )
    assert (
        c.post("/api/bluejay/dify/download", headers=headers, json={"ticket": ticket}).status_code
        == 422
    )
    print("Dify attachment, output download, cross-user isolation OK")
    from unittest.mock import patch
    from urllib.parse import urlsplit, parse_qs
    import jwt, httpx
    from cryptography.hazmat.primitives.asymmetric import rsa

    issuer = "https://identity.invalid"

    def fake_response(data):
        return httpx.Response(200, json=data, request=httpx.Request("GET", issuer))

    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
    jwk["kid"] = "local-test"
    discovery = dict(
        issuer=issuer,
        authorization_endpoint=issuer + "/authorize",
        token_endpoint=issuer + "/token",
        jwks_uri=issuer + "/keys",
    )
    with patch.dict(
        os.environ,
        BLUEJAY_OIDC_ISSUER=issuer,
        BLUEJAY_OIDC_CLIENT_ID="bluejay",
        BLUEJAY_OIDC_CLIENT_SECRET=secrets.token_urlsafe(32),
        BLUEJAY_OIDC_REDIRECT_URI="https://testserver/chat/",
    ):
        res = c.post(
            "/api/bluejay/hr",
            headers=headers,
            json={
                "confirm": True,
                "employees": [
                    {"username": "linked", "display_name": "Linked", "subject": "hr-sub"}
                ],
            },
        )
        assert res.is_success, res.text
        with patch(
            "app.bluejay_oidc.httpx.get",
            side_effect=[
                fake_response(discovery),
                fake_response(discovery),
                fake_response({"keys": [jwk]}),
            ],
        ):
            login = c.get("https://testserver/api/bluejay/sso/start", follow_redirects=False)
            params = parse_qs(urlsplit(login.headers["location"]).query)
            now = int(time.time())
            identity = jwt.encode(
                {
                    "sub": "hr-sub",
                    "aud": "bluejay",
                    "iss": issuer,
                    "iat": now,
                    "exp": now + 60,
                    "nonce": params["nonce"][0],
                },
                rsa_key,
                algorithm="RS256",
                headers={"kid": "local-test"},
            )
            with patch(
                "app.bluejay_oidc.httpx.post", return_value=fake_response({"id_token": identity})
            ):
                callback = c.post(
                    "https://testserver/api/bluejay/sso/complete",
                    json={"state": params["state"][0], "code": "fixture"},
                )
                assert callback.is_success and callback.json()["user"]["username"] == "linked", (
                    callback.status_code
                )
    print("OIDC local issuer and HR linkage OK")
    package = root / "official" / "example"
    package.mkdir()
    (package / "skill.md").write_text(
        "---\nid: demo-bluejay\nname: Bluejay\nlicense: Internal\nvisibility: company\ntags: [demo]\n---\nSay hello.",
        encoding="utf8",
    )
    with Session(engine) as db:
        aid = db.exec(select(AgentProfile).where(AgentProfile.name == "IT")).first().id
        db.add(
            ModelConfig(
                tenant_id="tenant_demo",
                name="mock",
                model="local",
                base_url=url,
                api_key_encrypted=encrypt_secret(secrets.token_hex(16)),
                trust_status="legacy_trusted",
                is_default=True,
            )
        )
        db.commit()
        from app.agents.branching import model_for_agent

        assert model_for_agent(db, "tenant_demo", aid).model == "local"
        special = ModelConfig(
            tenant_id="tenant_demo",
            name="special",
            model="dedicated",
            base_url=url,
            api_key_encrypted=encrypt_secret(secrets.token_hex(16)),
            trust_status="legacy_trusted",
        )
        db.add(special)
        db.commit()
        path = "/api/enterprise/agents/" + aid + "/models"
        payload = dict(
            tenant_id="tenant_demo", bindings=[dict(role="default", model_config_id=special.id)]
        )
        assert c.put(path, headers=headers, json=payload).status_code == 200
        assert model_for_agent(db, "tenant_demo", aid).model == "dedicated"
        assert model_for_agent(db, "tenant_demo", "bluejay-workspace").model == "local"
        print("Model routing OK")
        for _ in range(14):
            skill = db.exec(select(GeneralSkill).where(GeneralSkill.slug == "demo-bluejay")).first()
            if skill:
                break
            db.rollback()
            time.sleep(0.5)
        assert skill and skill.status == "published"
        source = package / "skill.md"
        source.write_text(
            source.read_text(encoding="utf8").replace("Say hello.", "Updated."), encoding="utf8"
        )
        for _ in range(15):
            db.rollback()
            db.refresh(skill)
            if "Updated." in skill.skill_markdown:
                break
            time.sleep(0.5)
        assert "Updated." in skill.skill_markdown
        assert any(s["status"] == "official" for s in c.get(skill_url, headers=other).json())
        print("Official skill create and update OK")
    r = c.post(
        "/api/chat/turn",
        headers=headers,
        json=dict(tenant_id="tenant_demo", agent_id=aid, message="hello"),
    )
    print("Native DSH delegation", r.status_code)
    assert "DIFY_OK" in r.json()["reply"]
    r = c.post(
        "/api/chat/turn",
        headers=other,
        json=dict(tenant_id="tenant_demo", agent_id="bluejay-workspace", message="hello"),
    )
    assert "DIFY_OK" in r.json()["reply"], r.json()["reply"]
    print("Member general workspace OK")
    from app.db.models import Message

    sid = r.json()["session_id"]
    meter = c.get("/api/bluejay/meter", headers=other, params={"sid": sid})
    assert meter.json()["tokens"] >= 18 and meter.json()["used"] == 4, meter.text
    assert c.get("/api/bluejay/meter", headers=headers, params={"sid": sid}).status_code == 404
    with Session(engine) as db:
        config_id = db.exec(select(ModelConfig)).first().id
    limit_url = "/api/bluejay/context-limit/" + config_id
    assert c.put(limit_url, json={"tokens": 8192}, headers=other).status_code == 403
    assert c.put(limit_url, json={"tokens": 8192}, headers=headers).is_success
    assert (
        c.get("/api/bluejay/meter", headers=other, params={"config_id": config_id}).json()["limit"]
        == 8192
    )
    with Session(engine) as db:
        mid = (
            db.exec(select(Message).where(Message.session_id == sid, Message.role == "assistant"))
            .first()
            .id
        )
        db.add(Message(session_id=sid, role="user", content="LATER", tenant_id="tenant_demo"))
        db.commit()
    path = f"/api/bluejay/answers/{sid}/{mid}"
    assert c.post(path + "/branch", headers=headers).status_code == 404
    branch = c.post(path + "/branch", headers=other).json()["session_id"]
    thread = c.post(path + "/thread", headers=other).json()["session_id"]
    assert thread == c.post(path + "/thread", headers=other).json()["session_id"] != branch
    with Session(engine) as db:
        assert not db.exec(
            select(Message).where(Message.session_id == branch, Message.content == "LATER")
        ).first()
    for target in ("bluejay-workspace", "dify"):
        data = dict(
            source=sid,
            message=mid,
            target=target,
            excerpt="DIFY_OK",
            instruction="Continue",
            nonce=secrets.token_hex(16),
        )
        sent = c.post("/api/bluejay/dispatch", headers=other, json=data)
        assert sent.is_success, sent.text
        assert c.post("/api/bluejay/dispatch", headers=other, json=data).status_code == 409
    board = c.get("/api/bluejay/board", headers=other).json()
    assert c.get("/api/bluejay/trace/" + sid, headers=headers).status_code == 404
    assert c.get("/api/bluejay/trace/" + sid, headers=other).json()["events"]
    assert (
        len([row for row in board if row["kind"] == "转交" and row["status"] == "completed"]) == 2
    ), board
    print("Branch, thread, native and Dify hooks, board OK", [row["tokens"] for row in board])
    from concurrent.futures import ThreadPoolExecutor

    release = threading.Event()

    def slow_reply(*args):
        assert release.wait(15)
        yield "DIFY_OK"

    with patch("app.bluejay_work.dify", slow_reply), ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [
            pool.submit(
                c.post,
                "/api/bluejay/dispatch",
                headers=other,
                json=dict(data, nonce=secrets.token_hex(16)),
            )
            for _ in range(3)
        ]
        try:
            for _ in range(60):
                states = [
                    r["status"]
                    for r in c.get("/api/bluejay/board", headers=other).json()
                    if r["kind"] == "转交"
                ]
                if states.count("running") == 2 and states.count("pending") == 1:
                    break
                time.sleep(0.1)
            else:
                raise AssertionError(states)
        finally:
            release.set()
        for job in jobs:
            response = job.result()
            assert response.is_success, response.text
    print("Three concurrent handoffs, two active, one waiting OK")
    from app.bluejay import propose
    from types import SimpleNamespace

    ctx = SimpleNamespace(
        tenant_id="tenant_demo", user_id=member.json()["user"]["id"], session_id="test"
    )
    server.export_mode = True
    r = c.post(
        "/api/chat/turn",
        headers=other,
        json=dict(tenant_id="tenant_demo", agent_id="bluejay-workspace", message="export test.txt"),
    )
    pending = c.get("/api/bluejay/exports", headers=other).json()
    assert len(pending) == 1 and pending[0]["session"] == r.json()["session_id"], pending
    assert not list((root / "export").rglob("test.txt"))
    key = pending[0]["id"]
    route = "/api/bluejay/exports/" + key + "/allow"
    assert c.post(route, headers=headers).status_code == 409
    assert c.put("/api/bluejay/export-mode?mode=sandbox", headers=other).is_success
    assert c.post(route, headers=other).status_code == 403
    with Session(engine) as db:
        try:
            propose(db, ctx, "write", "test.txt", "blocked")
        except ValueError:
            pass
        else:
            raise AssertionError("Sandbox only policy ignored")
    assert c.get("/api/bluejay/export-mode", headers=headers).json()["mode"] == "confirm"
    assert c.put("/api/bluejay/export-mode?mode=confirm", headers=other).is_success
    assert c.post(route, headers=other).status_code == 200
    assert c.post(route, headers=other).status_code == 409
    assert next((root / "export").rglob("test.txt")).read_text() == "hello"
    with Session(engine) as db:
        target = next((root / "export").rglob("test.txt"))

        def decision(op, choice, changed=False):
            request_id = propose(db, ctx, op, "test.txt", "" if op == "delete" else "second")["id"]
            if changed:
                target.write_text("modified")
            return c.post(
                "/api/bluejay/exports/" + request_id + "/" + choice, headers=other
            ).status_code

        assert decision("delete", "deny") == 200 and target.exists()
        assert decision("write", "allow", True) == 409 and target.read_text() == "modified"
        assert decision("write", "allow") == 200 and target.read_text() == "second"
        assert decision("delete", "allow") == 200 and not target.exists()
    print("Owner approval, replay, denial, edit, changed target and delete OK")
    from app.config import Settings
    from pydantic import ValidationError

    for bad in ("", "admin", "a" * 48, "change-me-in-development"):
        try:
            Settings(app_secret=bad)
        except ValidationError:
            continue
        raise AssertionError("weak key accepted")
    print("Weak signing keys rejected")
server.shutdown()
