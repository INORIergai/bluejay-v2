"""Exercise a fresh V2 install, real employee UI, HTTP gateway and Word downloads."""

import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import uvicorn
from docx import Document

REPO = Path(__file__).resolve().parents[1]
SECRET = secrets.token_urlsafe(32)
LINES = [
    "星河试点线已完成首轮工艺验证，验证范围不含新机种。",
    "来料共 1200 件，其中 80 件已隔离，复验结论待定。",
    "排产前需确认可用库存与客户要求，供应商尚未承诺补料日期。",
]
TITLES = ["试点进展与范围", "来料与质量风险", "下一步安排"]
BODIES = [
    LINES[0] + " 新机种仍需要单独的验证记录。",
    LINES[1] + " 隔离件暂不计入可用库存，避免高估齐套能力。",
    LINES[2] + " 建议生产计划员在复验结论明确后再更新排程。",
]


def response(context):
    def quote(i):
        return {"source": i, "quote": LINES[i - 1]}

    if "职责" in context:
        return {
            "title": "星河试点线交付进展报告"
            if context["类型"] == "蜂群写作"
            else "星河试点线交付风险研判",
            "style": "供生产例会使用，区分事实与建议。",
            "facts": [quote(1), quote(2)],
            "sections": [
                {"heading": h, "focus": "核对原文中的事实与限制", "sources": [i]}
                for i, h in enumerate(TITLES, 1)
            ],
        }
    if "本节" in context:
        (n,) = context["本节"]["sources"]
        assert context["原文"] == {str(n): LINES[n - 1]}
        return {
            "body": ("修订后，" if "原稿" in context else "") + BODIES[n - 1],
            "citations": [quote(n)],
            "gaps": ["补料日期"] if n == 3 else [],
        }
    if "分稿" in context:
        edited = context["类型"] == "蜂群写作" and "修订后" not in str(context)
        return {
            "summary": "工艺验证覆盖试点线。隔离件的复验结论和补料日期尚未确定，建议暂缓承诺交期。",
            "bodies": BODIES if edited else [],
        }
    assert "正文" in context
    return {"passed": True, "issues": []}


class Gateway(BaseHTTPRequestHandler):
    calls: ClassVar[list[str]] = []
    errors: ClassVar[list[str]] = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == "Bearer " + SECRET
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            assert set(body) == {"model", "messages", "max_tokens", "stream", "temperature", "n"}
            assert body["model"] == "internal-test" and not body["stream"] and body["n"] == 1
            assert [m["role"] for m in body["messages"]] == ["system", "user"]
            context = json.loads(body["messages"][1]["content"])
            self.calls.append(context["类型"])
            value = response(context)
            time.sleep(3 if "停止测试" in context["任务"] else 0.35)
            payload = {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(value, ensure_ascii=False),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 520, "completion_tokens": 180, "total_tokens": 700},
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass  # The cancellation case intentionally closes its connection.
        except Exception as error:  # noqa: BLE001 - collect fixture failures without logging the request
            self.errors.append(type(error).__name__)
            self.send_error(400)


def check(root: Path, gateway):
    password = secrets.token_urlsafe(32)
    base = f"http://127.0.0.1:{gateway.server_port}/v1"
    for name in ("data", "workspace", "export", "official"):
        (root / name).mkdir()
    os.environ.update(
        ULTRARAG_DATA_DIR=str(root / "data"),
        ULTRARAG_DOTENV=str(root / "absent"),
        DATABASE_URL="sqlite:///" + (root / "data" / "test.db").as_posix(),
        APP_SECRET=secrets.token_urlsafe(48),
        STAFFDECK_INITIAL_ADMIN_PASSWORD=password,
        STAFFDECK_DISTRIBUTION_MANIFEST=str(REPO / "distribution" / "manifest.json"),
        BLUEJAY_TENANT="tenant_demo",
        BLUEJAY_EXPORT_ROOT=str(root / "export"),
        BLUEJAY_SKILLS=str(root / "official"),
        BLUEJAY_WORKSPACE_ROOT=str(root / "workspace"),
        BLUEJAY_COLLABORATION_BASE_URL=base,
        BLUEJAY_COLLABORATION_TOKENS="160000",
        HARNESS_V3_HOME=str(root / "engine-home"),
        HARNESS_V3_ENABLED="true",
        HARNESS_RUNTIME_CONFIG_PATH=str(root / "data" / "assembly.json"),
        DEMO_SEED_ENABLED="false",
        HARNESS_V3_FALLBACK_TO_V2="false",
        BLUEJAY_MANAGED_SERVICES="{}",
    )
    from staffdeck_harness.distribution.bootstrap import configure_environment

    configure_environment()
    from sqlmodel import Session

    from app.db.database import engine
    from app.db.models import ModelConfig
    from app.security.encryption import encrypt_secret
    from single_port_app import app

    assert Path(engine.url.database).resolve().is_relative_to(root)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(600):
                if server.started or not thread.is_alive():
                    break
                time.sleep(0.1)
            assert server.started
            with Session(engine) as db:
                db.add(
                    ModelConfig(
                        name="内网联调",
                        tenant_id="tenant_demo",
                        model="internal-test",
                        api_key_encrypted=encrypt_secret(SECRET),
                        base_url=base,
                        is_default=True,
                    )
                )
                db.commit()
            (root / "sample.txt").write_text("\n".join(LINES), encoding="utf8")
            report_dir = Path(tempfile.mkdtemp(prefix="bluejay-v2-collaboration-"))
            print("Synthetic evidence:", report_dir, flush=True)
            env = {
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in {
                    "APPDATA",
                    "LOCALAPPDATA",
                    "PATH",
                    "TEMP",
                    "TMP",
                    "SYSTEMROOT",
                    "USERPROFILE",
                    "PROGRAMFILES",
                    "PROGRAMFILES(X86)",
                    "BLUEJAY_PLAYWRIGHT_PATH",
                    "BLUEJAY_EDGE_PATH",
                }
            }
            subprocess.run(
                ["node", str(REPO / "scripts" / "collaboration-check.cjs")],
                check=True,
                input=json.dumps(
                    {
                        "port": port,
                        "password": password,
                        "output": str(report_dir),
                        "root": str(root),
                    }
                ),
                text=True,
                env=env,
                timeout=140,
            )
            paragraphs = [p.text for p in Document(report_dir / "report.docx").paragraphs]
            assert BODIES[1] in paragraphs and any(
                "材料 2" in p and LINES[1] in p for p in paragraphs
            )
            assert not Gateway.errors and 15 <= len(Gateway.calls) <= 16
            print("Word verified. Text-only calls:", len(Gateway.calls))
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            engine.dispose()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp,
        ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as gateway,
    ):
        threading.Thread(target=gateway.serve_forever, daemon=True).start()
        try:
            check(Path(tmp).resolve(), gateway)
        finally:
            gateway.shutdown()
