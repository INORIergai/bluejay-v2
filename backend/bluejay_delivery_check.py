"""Offline HTTP integration with a scripted model, real StaffDeck agent tools and downloads."""

import os, json, threading, secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Stub(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "text/event-stream"
            if body.get("stream") or self.path.endswith("chat-messages")
            else "application/json",
        )
        self.end_headers()
        if self.path.endswith("chat-messages"):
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
        elif "mcp__staffdeck__sandbox_execute" in tools:
            results = [m for m in body["messages"] if m["role"] == "tool"]
            n = len(results)
            if results:
                print("feedback", str(results[-1]["content"])[:180], flush=True)
            if n < len(self.server.actions):
                tool, args = self.server.actions[n]
                print("call", tool, flush=True)
                msg = {
                    "role": "assistant",
                    "tool_calls": [
                        dict(
                            index=0,
                            id="call_" + str(n),
                            type="function",
                            function=dict(
                                name="mcp__staffdeck__sandbox_execute",
                                arguments=json.dumps(dict(tool=tool, arguments=args)),
                            ),
                        )
                    ],
                }
            else:
                msg["content"] = "步骤已结束，请查阅交付物。"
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
            usage=dict(
                prompt_tokens=4,
                completion_tokens=2,
                total_tokens=6,
                prompt_tokens_details={"cached_tokens": 2},
            ),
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
    STAFFDECK_INITIAL_ADMIN_PASSWORD=secrets.token_urlsafe(26),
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


from app.db.models import Message
from io import BytesIO
from docx import Document


def test_personal_drive(c, headers, sid, files, got):
    # Only run against disposable synthetic mounts.
    out = Path("/mnt/bluejay-m/tenant_demo/distribution-admin/_agent_output")
    folder = "qa-" + secrets.token_hex(5)
    target = "M:/_agent_output/" + folder

    def plan(destination, **kwargs):
        return c.post("/api/bluejay/drive/" + sid, json=dict(target=destination, **kwargs), headers=headers)

    def decide(response, choice="allow"):
        assert response.status_code == 200, response.text[:100]
        return c.post("/api/bluejay/exports/" + response.json()["id"] + "/" + choice, headers=headers)

    for path in ["M:/test", "M:/_agent_output/../test", "D:/test"]:
        assert plan(path, operation="mkdir").status_code == 409
    request = plan(target, operation="mkdir")
    assert not (out / folder).exists()
    assert decide(request).json()["state"] == "done"
    assert decide(request).status_code == 409
    denied = plan(target + "/deny.txt", operation="text", content="private")
    assert decide(denied, "deny").json()["state"] == "denied"
    assert not (out / folder / "deny.txt").exists()
    race = plan(target + "/race.txt", operation="text", content="new")
    (out / folder / "race.txt").write_bytes(b"existing")
    assert decide(race).status_code == 409
    assert (out / folder / "race.txt").read_bytes() == b"existing"
    assert {"weekly.xlsx", "weekly.docx"} <= got.keys()
    for item in files:
        name = item["path"]
        args = dict(operation="artifact", task_frame_id=item["task_frame_id"], path=name)
        request = plan(target + "/" + name, **args)
        assert not (out / folder / name).exists()
        assert decide(request).json()["state"] == "done"
        assert (out / folder / name).read_bytes() == got[name]
        assert plan(target + "/" + name, **args).status_code == 409
    print("PASS personal drive: mkdir, deny, replay, race, docx, xlsx", flush=True)


def run(c):
    with Session(engine) as db:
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
    auth = c.post(
        "/api/auth/login", json=dict(username="admin", tenant_id="tenant_demo", password=password)
    )
    headers = {"Authorization": "Bearer " + auth.json()["token"]}
    for role, question, actions in [
        (
            "fullstack-engineer",
            "实现一个进度百分比函数，兼容总量为零，提交变更说明。",
            [
                (
                    "write_file",
                    dict(
                        path="progress.py",
                        content="def percent(done, total):\n    return round(done * 100 / total)\n",
                    ),
                ),
                (
                    "edit_file",
                    dict(
                        path="progress.py",
                        old_text="return round(done * 100 / total)",
                        new_text="return round(done * 100 / total) if total else 0",
                    ),
                ),
                ("read_file", dict(path="progress.py")),
                (
                    "write_file",
                    dict(
                        path="review.md",
                        content="# 变更评审\n\n- 需求：把完成量换算为整数百分比。\n- 边界：总量为零时返回 0。\n- 复核：1/4 为 25%，0/0 为 0。",
                    ),
                ),
            ],
        ),
        (
            "office-assistant",
            "整理周会决议与跟进表，输出 Word。",
            [
                (
                    "render_office",
                    dict(
                        path="weekly.docx",
                        title="项目周会纪要",
                        sections=[
                            dict(heading="本周决议", paragraphs=["下周开展试点，先完成数据核对。"])
                        ],
                        columns=["行动项", "负责人", "状态"],
                        rows=[["核对数据", "项目组", "进行中"], ["安排试点", "运营组", "待确认"]],
                    ),
                ),
                ("render_office", dict(path="weekly.xlsx", title="周报", columns=["任务"], rows=[["核对数据"]])),
            ],
        ),
    ]:
        server.actions = actions
        result = c.post(
            "/api/chat/turn",
            headers=headers,
            json=dict(tenant_id="tenant_demo", agent_id="bluejay-" + role, message=question),
        )
        print(role, result.status_code, result.text[:210], flush=True)
        sid = result.json()["session_id"]
        with Session(engine) as db:
            reply = db.exec(
                select(Message).where(Message.session_id == sid, Message.role == "assistant")
            ).first()
            files = reply.metadata_json.get("harness_artifacts", [])
        print("FILES", sid, [x["path"] for x in files], flush=True)
        activity = c.get("/api/bluejay/activity/" + sid, headers=headers)
        assert activity.is_success, activity.text
        assert files
        got = {}
        for item in files:
            download = c.get(
                "/api/chat/sessions/" + sid + "/artifacts/" + item["task_frame_id"],
                params=dict(path=item["path"], tenant_id="tenant_demo"),
                headers=headers,
            )
            assert download.status_code == 200, download.text[:100]
            got[item["path"]] = download.content
        if role == "office-assistant":
            item = next(item for item in files if item["path"] == "weekly.docx")
            if os.getenv("BLUEJAY_TEST_PERSONAL_MOUNT") == "1":
                test_personal_drive(c, headers, sid, files, got)
            preview = c.get(
                "/api/chat/sessions/" + sid + "/artifacts/" + item["task_frame_id"],
                params=dict(path=item["path"], tenant_id="tenant_demo", preview=True),
                headers=headers,
            )
            assert "核对数据" in preview.text, preview.text[:100]
            from openpyxl import load_workbook
            workbook = load_workbook(BytesIO(got["weekly.xlsx"]), read_only=True, data_only=True)
            try:
                assert any("核对数据" in row for row in workbook.active.values)
            finally:
                workbook.close()
            document = Document(BytesIO(got["weekly.docx"]))
            assert (
                document.tables[0].cell(1, 0).text == "核对数据"
                and document.paragraphs[0].text == "项目周会纪要"
            )
        else:
            assert (
                b"if total else 0" in got["progress.py"] and "变更评审" in got["review.md"].decode()
            )
    print("PASS deliveries", flush=True)


password = os.environ["STAFFDECK_INITIAL_ADMIN_PASSWORD"]
with TestClient(app) as c:
    run(c)
