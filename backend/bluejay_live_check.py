"""Opt-in LAN acceptance. Run in a fresh Python process with synthetic data only.

Requires BLUEJAY_CHECK_MODEL_URL, BLUEJAY_CHECK_MODEL, BLUEJAY_CHECK_MODEL_KEY,
BLUEJAY_CHECK_DIFY_URL and BLUEJAY_CHECK_DIFY_KEY (a Chatflow echoing the query).
Optionally set BLUEJAY_CHECK_FILE_KEY for a Workflow returning text and original file.
"""

import json
import os
import secrets
import tempfile
from io import BytesIO
from pathlib import Path

from docx import Document


def main():
    settings = {
        name: os.environ.pop("BLUEJAY_CHECK_" + name)
        for name in ("MODEL_URL", "MODEL", "MODEL_KEY", "DIFY_URL", "DIFY_KEY")
    }
    file_key = os.environ.pop("BLUEJAY_CHECK_FILE_KEY", None)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        for name in ("data", "workspace", "export", "official"):
            (root / name).mkdir()
        password = secrets.token_urlsafe(26)
        os.environ.update(
            ULTRARAG_DATA_DIR=str(root / "data"),
            DATABASE_URL="sqlite:///" + str(root / "data" / "skill_agent_loop.db"),
            APP_SECRET=secrets.token_urlsafe(48),
            STAFFDECK_INITIAL_ADMIN_PASSWORD=password,
            BLUEJAY_EXPORT_ROOT=str(root / "export"),
            BLUEJAY_SKILLS=str(root / "official"),
            BLUEJAY_WORKSPACE_ROOT=str(root / "workspace"),
            HARNESS_V3_FALLBACK_TO_V2="false",
        )
        from staffdeck_harness.distribution.bootstrap import configure_environment

        configure_environment()
        from fastapi.testclient import TestClient

        from single_port_app import app

        with TestClient(app) as client:
            tenant = "tenant_demo"
            login = client.post(
                "/api/auth/login",
                json={"tenant_id": tenant, "username": "admin", "password": password},
            )
            client.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["token"]
            config = client.post(
                "/api/enterprise/model-configs?verify_before_save=true",
                json={
                    "tenant_id": tenant,
                    "name": "LAN",
                    "model": settings["MODEL"],
                    "base_url": settings["MODEL_URL"],
                    "api_key": settings["MODEL_KEY"],
                    "enabled": True,
                    "is_default": True,
                },
            )
            assert config.raise_for_status().json()["trust_status"] == "verified"
            url = "/api/bluejay/dify"
            client.put(
                url, json={"endpoint": settings["DIFY_URL"], "api_key": settings["DIFY_KEY"]}
            ).raise_for_status()
            check_roles(client, tenant)
            if file_key:
                client.put(
                    url,
                    json={
                        "endpoint": settings["DIFY_URL"],
                        "mode": "Workflow",
                        "api_key": file_key,
                    },
                ).raise_for_status()
                content = secrets.token_hex(16).encode()
                upload = client.post(
                    url + "/upload", files={"file": ("check.txt", content, "text/plain")}
                )
                result = client.post(
                    url, json=dict(query="extract", **upload.raise_for_status().json())
                )
                rows = [json.loads(line) for line in result.raise_for_status().text.splitlines()]
                assert content.decode() in "".join(row.get("delta", "") for row in rows)
                ticket = rows[-1]["files"][0]
                assert client.post(url + "/download", json={"ticket": ticket}).content == content
                print("PASS file round trip")


def check_roles(client, tenant):
    from sqlmodel import Session, select

    from app.db.database import engine
    from app.db.models import Message

    for role, prompt in [
        (
            "fullstack-engineer",
            "使用沙箱工具写入 progress.py，实现 percent(done,total)，总量零返回0，否则返回整数百分比。再写入 review.md 简述边界。",
        ),
        (
            "office-assistant",
            "使用 render_office 生成 weekly.docx，标题项目周会纪要，表格列行动项、负责人，第一条核对数据、陈明。",
        ),
        ("workspace", "请调用 bluejay_dify 工具，query 为 BJ719，原样回复工具返回的内容。"),
    ]:
        response = client.post(
            "/api/chat/turn",
            json={"tenant_id": tenant, "agent_id": "bluejay-" + role, "message": prompt},
        )
        turn = response.raise_for_status().json()
        assert not turn.get("runtime_error_code"), role
        sid = turn["session_id"]
        if role == "workspace":
            assert "BJ719" in turn["reply"] and "Bluejay" in turn["reply"]
        else:
            with Session(engine) as db:
                replies = db.exec(
                    select(Message).where(Message.session_id == sid, Message.role == "assistant")
                )
                files = [f for m in replies for f in m.metadata_json.get("harness_artifacts", [])]
            found = {}
            for item in files:
                url = f"/api/chat/sessions/{sid}/artifacts/" + item["task_frame_id"]
                params = {"path": item["path"], "tenant_id": tenant}
                found[item["path"]] = client.get(url, params=params).raise_for_status().content
            if role == "office-assistant":
                doc = Document(BytesIO(found["weekly.docx"]))
                assert any(
                    "核对数据" in row.cells[0].text and "陈明" in row.cells[1].text
                    for table in doc.tables
                    for row in table.rows
                    if len(row.cells) >= 2
                )
            else:
                assert b"def percent(" in found["progress.py"] and found["review.md"].strip()
        print("PASS", role, flush=True)


if __name__ == "__main__":
    main()
