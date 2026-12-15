"""Enterprise adapters shared by the HTTP workspace and Harness MCP host."""

import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
import yaml
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlmodel import SQLModel, Session, select, Field as Column

from app.db.database import get_session, engine
from app.db.models import AgentProfile, GeneralSkill, User
from app.security.auth import get_current_user
from app.security.encryption import encrypt_secret, decrypt_secret

router = APIRouter(prefix="/api/bluejay")
log = logging.getLogger(__name__)


class ExportPolicy(SQLModel, table=True):
    tenant: str = Column(primary_key=True)
    owner: str = Column(primary_key=True)
    mode: str = "confirm"


def export_mode(db, tenant, owner):
    policy = db.get(ExportPolicy, (tenant, owner))
    return policy.mode if policy else "confirm"


@router.get("/export-mode")
def read_mode(user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    return {"mode": export_mode(db, user.tenant_id, user.id)}


@router.put("/export-mode")
def save_mode(
    mode: Literal["confirm", "sandbox"],
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    db.merge(ExportPolicy(tenant=user.tenant_id, owner=user.id, mode=mode))
    db.commit()
    return {"mode": mode}


class ExportRequest(SQLModel, table=True):
    id: str = Column(primary_key=True, default_factory=lambda: uuid4().hex)
    tenant: str
    owner: str
    session_id: str
    target: str
    operation: str
    payload: str
    previous: str
    expires: int
    state: str = "pending"


def export_path(tenant, owner, name, db=None):
    base = os.environ.get("BLUEJAY_EXPORT_ROOT")
    if (
        not base
        or not Path(base).is_absolute()
        or not re.fullmatch(r"[\w -]{1,100}\.(txt|md|csv|json)", name)
    ):
        raise ValueError("Select a plain document in the configured export directory")
    if re.fullmatch(r"(?i)(con|aux|prn|nul|com\d|lpt\d) *\..*", name):
        raise ValueError("Reserved name")
    if db is not None:
        from app.bluejay_catalog import delivery_path
        managed = delivery_path(db,tenant,owner,name)
        if managed is not None:
            return managed
    from app.core.harness_session_cleanup import harness_path_segment

    root = Path(base)
    if not root.is_dir() or root.resolve() != root:
        raise ValueError("Invalid export mount")
    for part in (tenant, owner):
        root = root / harness_path_segment(part)
        if root.is_symlink() or root.resolve() != root:
            raise ValueError("Invalid directory")
        root.mkdir(exist_ok=True)
    path = root / name
    if (
        path.is_symlink()
        or path.resolve() != path
        or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1))
    ):
        raise ValueError("Invalid target")
    return path


def fingerprint(path):
    if not path.exists():
        return "absent"
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def propose(db, ctx, operation, name, content=""):
    if export_mode(db, ctx.tenant_id, ctx.user_id) != "confirm":
        raise ValueError("当前文件授权仅限沙箱")
    from app.bluejay_catalog import DeliveryMount, deny
    mount = db.get(DeliveryMount, ctx.tenant_id)
    if mount and mount.name and operation != "write":
        user = db.get(User, ctx.user_id)
        if user and user.tenant_id == ctx.tenant_id:
            deny(db, user, "delivery", "共享交付仅允许新建文档")
        raise ValueError("Invalid identity")
    path = export_path(ctx.tenant_id, ctx.user_id, name, db)
    if (
        operation not in ("write", "delete")
        or len(content) > 65536
        or (operation == "delete" and content)
    ):
        raise ValueError("Invalid operation")
    item = ExportRequest(
        tenant=ctx.tenant_id,
        owner=ctx.user_id,
        session_id=ctx.session_id,
        operation=operation,
        payload=encrypt_secret(content),
        previous=fingerprint(path),
        target=str(path),
        expires=int(time.time()) + 600,
    )
    db.add(item)
    db.commit()
    return {"state": "pending", "id": item.id, "message": "等待本人确认，尚未执行"}


class DriveAction(BaseModel):
    operation: Literal["mkdir", "text", "artifact"]
    target: str = Field(min_length=1, max_length=1024)
    content: str = Field(default="", max_length=65536)
    task_frame_id: str = Field(default="", max_length=200)
    path: str = Field(default="", max_length=1024)


def owned_session(db, user, session_id):
    from app.db.models import ChatSession
    session = db.get(ChatSession, session_id)
    if not session or session.user_id != user.id or session.tenant_id != user.tenant_id:
        raise ValueError("Session unavailable")


def drive_data(db, user, session_id, action):
    from app.bluejay_drive import TEXT, MAX_EXPORT
    from app.api.chat import open_published_artifact

    owned_session(db, user, session_id)
    suffix = Path(action.target).suffix.lower()
    if action.operation == "mkdir":
        return None
    if action.operation == "text":
        if suffix not in TEXT or "\0" in action.content:
            raise ValueError("Invalid document")
        return action.content.encode("utf-8")
    if suffix not in TEXT | {".docx", ".xlsx", ".pptx", ".pdf"} or suffix != Path(action.path).suffix.lower():
        raise ValueError("Invalid artifact type")
    opened, _, digest = open_published_artifact(
        db, user.tenant_id, user, session_id, action.task_frame_id, action.path
    )
    try:
        if opened.size > MAX_EXPORT:
            raise ValueError("File too large")
        data = b"".join(opened.iter_bytes())
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Source changed")
        return data
    finally:
        opened.close()


@router.post("/drive/{session_id}")
def prepare_drive(session_id: str, action: DriveAction, user: User = Depends(get_current_user),
                  db: Session = Depends(get_session)):
    from app.bluejay_drive import write_target

    if export_mode(db, user.tenant_id, user.id) != "confirm":
        raise HTTPException(403, "当前仅限沙箱")
    try:
        owned_session(db, user, session_id)
        write_target(user.tenant_id, user.id, action.target, check_only=True)
        data = drive_data(db, user, session_id, action)
    except (ValueError, OSError):
        log.warning("drive denied tenant=%s owner=%s session=%s", user.tenant_id, user.id, session_id)
        raise HTTPException(409, "请检查本人 M 盘输出挂载、目录、文件类型和重名情况") from None
    item = ExportRequest(
        tenant=user.tenant_id, owner=user.id, session_id=session_id,
        operation="drive_" + action.operation, target=action.target,
        payload=encrypt_secret(action.model_dump_json()),
        previous=hashlib.sha256(data or b"").hexdigest(), expires=int(time.time()) + 600,
    )
    db.add(item)
    db.commit()
    return {"id": item.id, "state": "pending", "message": "请在本人确认中核对来源及目标，仅允许本次。尚未写入。"}


def export_description(row):
    raw = decrypt_secret(row.payload)
    if not row.operation.startswith("drive_"):
        return raw
    action = DriveAction.model_validate_json(raw)
    if action.operation == "artifact":
        return f"来源文件 {action.path} · SHA-256 {row.previous}"
    return action.content if action.operation == "text" else "新建一个空目录"


@router.get("/exports")
def exports(user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    rows = db.exec(
        select(ExportRequest).where(
            ExportRequest.tenant == user.tenant_id,
            ExportRequest.owner == user.id,
            ExportRequest.state == "pending",
            ExportRequest.expires > time.time(),
        )
    ).all()
    return [
        dict(
            id=r.id,
            target=r.target,
            operation=r.operation,
            session=r.session_id,
            content=export_description(r),
            previous=r.previous,
        )
        for r in rows
    ]


@router.post("/exports/{key}/{decision}")
def decide(
    key: str,
    decision: Literal["allow", "deny"],
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    if decision == "allow" and export_mode(db, user.tenant_id, user.id) != "confirm":
        raise HTTPException(403, "当前文件授权仅限沙箱")
    state = "executing" if decision == "allow" else "denied"
    changed = db.execute(
        update(ExportRequest)
        .where(
            ExportRequest.id == key,
            ExportRequest.tenant == user.tenant_id,
            ExportRequest.owner == user.id,
            ExportRequest.state == "pending",
            ExportRequest.expires > time.time(),
        )
        .values(state=state)
    )
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Request unavailable")
    db.commit()
    row = db.get(ExportRequest, key)
    try:
        if state == "executing" and row.operation.startswith("drive_"):
            from app.bluejay_drive import write_target
            action = DriveAction.model_validate_json(decrypt_secret(row.payload))
            data = drive_data(db, user, row.session_id, action)
            if (row.target != action.target or row.operation != "drive_" + action.operation
                    or hashlib.sha256(data or b"").hexdigest() != row.previous):
                raise ValueError("Source changed")
            write_target(row.tenant, row.owner, row.target, data)
            row.state = "done"
        elif state == "executing":
            path = export_path(row.tenant, row.owner, Path(row.target).name, db)
            if str(path) != row.target or fingerprint(path) != row.previous:
                raise ValueError("Target changed")
            if row.operation == "delete":
                if row.previous == "absent":
                    raise ValueError("Invalid target")
                path.unlink()
            elif row.previous == "absent":
                with path.open("x", encoding="utf8") as out:
                    out.write(decrypt_secret(row.payload))
            else:
                tmp = path.with_name(uuid4().hex + ".tmp")
                with tmp.open("x", encoding="utf8") as out:
                    out.write(decrypt_secret(row.payload))
                tmp.replace(path)
            row.state = "done"
    except (OSError, ValueError, HTTPException):
        row.state = "failed"
        raise HTTPException(409, "Target changed or unavailable")
    finally:
        if row.operation.startswith("drive_"):
            log.info("drive request=%s owner=%s session=%s state=%s", row.id, row.owner, row.session_id, row.state)
        row.payload = ""
        db.add(row)
        db.commit()
    return {"state": row.state}


class DifyBinding(SQLModel, table=True):
    tenant: str = Column(primary_key=True)
    agent_id: str
    endpoint: str
    encrypted: str


class DifySettings(BaseModel):
    mode: Literal["Chatflow", "Chatbot", "Agent", "Workflow", "Completion"] = "Chatflow"
    endpoint: str
    api_key: str = Field(min_length=1, max_length=2048)


@router.put("/dify")
def configure_dify(
    body: DifySettings, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    from urllib.parse import urlsplit

    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    url = urlsplit(body.endpoint)
    if (
        not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or not (
            url.scheme == "https"
            or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1"))
        )
    ):
        raise HTTPException(422, "Use an HTTPS service API base URL")
    binding = db.get(DifyBinding, user.tenant_id)
    if not binding:
        employee = AgentProfile(
            tenant_id=user.tenant_id,
            name="Dify 应用员工",
            description="Chatflow",
            metadata_json={
                "runtime": "dify",
                "owner_user_id": user.id,
                "hidden_from_staffdeck": True,
            },
        )
        db.add(employee)
        binding = DifyBinding(tenant=user.tenant_id, agent_id=employee.id)
    else:
        employee = db.get(AgentProfile, binding.agent_id)
        if not employee or employee.tenant_id != user.tenant_id:
            raise HTTPException(409, "员工不可用")
    employee.description = body.mode
    employee.metadata_json = {**employee.metadata_json, "dify_mode": body.mode}
    db.add(employee)
    binding.endpoint = body.endpoint.rstrip("/")
    binding.encrypted = encrypt_secret(body.api_key)
    db.add(binding)
    db.commit()
    return {"agent_id": binding.agent_id}


class DifyInput(BaseModel):
    query: str = Field(min_length=1, max_length=32000)
    inputs: dict = Field(default_factory=dict)
    conversation: str = ""
    attachment: str = ""


def dify_config(tenant, owner):
    with Session(engine) as db:
        binding = db.get(DifyBinding, tenant)
        employee = db.get(AgentProfile, binding.agent_id) if binding else None
        if not employee or employee.tenant_id != tenant or employee.status != "active":
            raise ValueError("Configure an active Dify employee")
        url = binding.endpoint
        key = decrypt_secret(binding.encrypted)
        mode = employee.metadata_json.get("dify_mode", "Chatflow")
    identity = hashlib.sha256(json.dumps([tenant, owner]).encode()).hexdigest()
    scope = hashlib.sha256(json.dumps([identity, url, key, mode]).encode()).hexdigest()
    return url, key, identity, mode, scope


def seal(scope, kind, value):
    return encrypt_secret(json.dumps([scope, kind, int(time.time()) + 3600, value]))


def unseal(scope, kind, value):
    saved, purpose, expires, data = json.loads(decrypt_secret(value))
    if saved != scope or purpose != kind or expires < time.time():
        raise ValueError("关联已过期")
    return data


def _workflow_output(value, scope, extra):
    """Keep signed Dify file locations behind user-bound download tickets."""
    if isinstance(value, list):
        return [_workflow_output(item, scope, extra) for item in value]
    if not isinstance(value, dict):
        return value
    if "dify_model_identity" in value or ("url" in value and "transfer_method" in value):
        if extra is not None and value.get("url"):
            extra.setdefault("files", []).append(seal(scope, "download", value["url"]))
        return {k: value[k] for k in ("filename", "mime_type", "size", "type") if k in value}
    return {key: _workflow_output(item, scope, extra) for key, item in value.items()}


def dify(tenant, owner, body, extra=None):
    url, key, identity, mode, scope = dify_config(tenant, owner)
    payload = dict(inputs=body.inputs.copy(), response_mode="streaming", user=identity)
    if mode in ("Workflow", "Completion"):
        route = "/workflows/run" if mode == "Workflow" else "/completion-messages"
        payload["inputs"].setdefault("query", body.query)
    else:
        route = "/chat-messages"
        payload["query"] = body.query
        if body.conversation:
            payload["conversation_id"] = unseal(scope, "conversation", body.conversation)
    if body.attachment:
        file = unseal(scope, "upload", body.attachment)
        payload["files"] = [file]
        if mode == "Workflow":
            payload["inputs"].setdefault("file", file)
    with httpx.stream(
        "POST",
        url + route,
        headers={"Authorization": f"Bearer {key}"},
        json=payload,
        timeout=90,
        trust_env=False,
    ) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            data = json.loads(line[5:])
            event = data.get("event")
            if extra is not None and data.get("conversation_id"):
                extra["conversation"] = seal(scope, "conversation", data["conversation_id"])
            if event in ("message", "agent_message"):
                yield data.get("answer", "")
            elif event == "message_file" and extra is not None and data.get("url"):
                extra.setdefault("files", []).append(seal(scope, "download", data["url"]))
            elif event == "workflow_finished" and mode == "Workflow":
                result = data.get("data") or {}
                if result.get("status") != "succeeded":
                    raise ValueError("Workflow failed")
                outputs = result.get("outputs", {})
                yield json.dumps(_workflow_output(outputs, scope, extra), ensure_ascii=False)
                return
            elif event == "message_end":
                return
            elif event == "error":
                raise ValueError("Dify failed")
    raise ValueError("Incomplete Dify stream")


from fastapi import UploadFile, Response


@router.post("/dify/upload")
def upload(file: UploadFile, user: User = Depends(get_current_user)):
    content = file.file.read(10 * 1024 * 1024 + 1)
    if not content or len(content) > 10 * 1024 * 1024:
        raise HTTPException(413)
    try:
        url, key, identity, mode, scope = dify_config(user.tenant_id, user.id)
        result = (
            httpx.post(
                url + "/files/upload",
                headers={"Authorization": f"Bearer {key}"},
                data={"user": identity},
                files={
                    "file": (Path(file.filename or "document.txt").name, content, file.content_type)
                },
                timeout=60,
                trust_env=False,
            )
            .raise_for_status()
            .json()
        )
        kind = (file.content_type or "").split("/")[0]
        return {
            "attachment": seal(
                scope,
                "upload",
                {
                    "upload_file_id": result["id"],
                    "transfer_method": "local_file",
                    "type": kind if kind in ("image", "audio", "video") else "document",
                },
            )
        }
    except (ValueError, KeyError, httpx.HTTPError):
        raise HTTPException(422, "上传失败") from None


class Download(BaseModel):
    ticket: str


@router.post("/dify/download")
def download(body: Download, user: User = Depends(get_current_user)):
    from urllib.parse import urljoin, urlsplit

    try:
        url, _, _, _, scope = dify_config(user.tenant_id, user.id)
        target = urljoin(url, unseal(scope, "download", body.ticket))
        dest = urlsplit(target)
        base = urlsplit(url)
        if (dest.scheme, dest.netloc) != (base.scheme, base.netloc) or not dest.path.startswith(
            "/files/"
        ):
            raise ValueError()
        with httpx.stream("GET", target, timeout=30, trust_env=False) as response:
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_bytes():
                content.extend(chunk)
                if len(content) > 20 * 1024 * 1024:
                    raise HTTPException(413)
            return Response(
                bytes(content),
                media_type="application/octet-stream",
                headers={"Content-Disposition": "attachment", "Cache-Control": "no-store"},
            )
    except (ValueError, httpx.HTTPError):
        raise HTTPException(422, "文件不可用") from None


@router.post("/dify")
def chat(body: DifyInput, user: User = Depends(get_current_user)):
    def events():
        try:
            extra = {}
            for chunk in dify(user.tenant_id, user.id, body, extra):
                yield json.dumps({"delta": chunk}) + "\n"
            yield json.dumps({"done": True, **extra}) + "\n"
        except (ValueError, httpx.HTTPError):
            yield '{"error":"Dify 服务未配置、会话过期或请求未完成"}\n'

    return StreamingResponse(events(), media_type="application/x-ndjson")


def sync_skills(root, tenant, db, *, commit=True):
    if not root.is_dir():
        raise ValueError("Official skill mount unavailable")
    files = list(root.glob("*/[Ss][Kk][Ii][Ll][Ll].[Mm][Dd]"))
    files.extend(root.glob("[Ss][Kk][Ii][Ll][Ll].[Mm][Dd]"))
    seen = set()
    for path in files:
        if path.resolve() != path or path.stat().st_size > 512000:
            raise ValueError("Invalid skill path")
        text = path.read_text(encoding="utf-8-sig")
        start, header, body = text.split("---", 2)
        meta = yaml.safe_load(header)
        slug = meta["id"]
        if (
            start.strip()
            or slug in seen
            or not re.fullmatch(r"[a-z0-9-]{1,64}", slug)
            or not body.strip()
            or not meta["name"]
            or not isinstance(meta["tags"], list)
            or meta["visibility"] != "company"
            or meta["license"] not in ("MIT", "Apache-2.0", "Internal")
        ):
            raise ValueError("Invalid skill metadata")
        seen.add(slug)
        package = []
        candidates = (
            path.parent.rglob("*")
            if path.parent != root
            else [path, *(root / "scripts").rglob("*")]
        )
        for file in sorted(candidates):
            if file.is_symlink() or file.resolve() != file:
                raise ValueError("Invalid skill link")
            if file.is_file():
                if file.stat().st_size > 512000 or len(package) >= 64:
                    raise ValueError("Package too large")
                relative = file.relative_to(path.parent).as_posix()
                content = file.read_text(encoding="utf-8-sig")
                if file.suffix.lower() not in (
                    ".md",
                    ".txt",
                    ".json",
                    ".yaml",
                    ".yml",
                    ".csv",
                    ".py",
                    ".js",
                    ".mjs",
                    ".sh",
                    ".ps1",
                ):
                    raise ValueError("Unsupported official skill file type")
                if file.suffix.lower() in (".py", ".js", ".mjs", ".sh", ".ps1"):
                    if not relative.startswith("scripts/") or re.search(
                        r"(?i)\b(subprocess|socket|child_process|eval|exec|invoke-expression|curl|wget)\b",
                        content,
                    ):
                        raise ValueError("Script requires security review")
                package.append(dict(path=relative, content=content))
        digest = hashlib.sha256(json.dumps(package).encode()).hexdigest()
        row = db.exec(
            select(GeneralSkill).where(GeneralSkill.tenant_id == tenant, GeneralSkill.slug == slug)
        ).first()
        if row and not row.metadata_json.get("bluejay_official"):
            raise ValueError("Existing user skill")
        if row and row.metadata_json.get("digest") == digest:
            continue
        row = row or GeneralSkill(tenant_id=tenant, slug=slug)
        row.name = meta["name"]
        row.description = meta.get("description", body.strip()[:160])
        row.skill_markdown = text
        row.skill_files_json = package
        row.metadata_json = {**meta, "bluejay_official": True, "digest": digest}
        from app.agents.branching import mark_resource_open_gallery

        mark_resource_open_gallery(row)
        row.status = "published"
        row.permissions_json = {"network": False, "python": False}
        db.add(row)
        db.flush()
        from app.agents.branching import ensure_open_gallery_binding

        ensure_open_gallery_binding(
            db,
            tenant,
            "general_skill",
            row.id,
            metadata_json={"bluejay_official": True},
            revive=True,
        )
    for row in db.exec(select(GeneralSkill).where(GeneralSkill.tenant_id == tenant)):
        if row.metadata_json.get("bluejay_official") and row.slug not in seen:
            row.status = "archived"
            row.metadata_json = {**row.metadata_json, "digest": ""}
            db.add(row)
    if commit:
        db.commit()


def watch_skills(app):
    source = os.getenv("BLUEJAY_SKILLS")
    if not source:
        return
    from app.bluejay_presets import initialize_presets

    with Session(engine) as db:
        initialize_presets(
            db, Path(source).resolve(strict=True), os.getenv("BLUEJAY_TENANT", "tenant_demo")
        )
    stop = threading.Event()
    app.state.bluejay_stop = stop

    def worker():
        while not stop.is_set():
            try:
                root = Path(source).resolve(strict=True)
                with Session(engine) as db:
                    sync_skills(root, os.getenv("BLUEJAY_TENANT", "tenant_demo"), db)
            except Exception:
                log.exception("Official skill refresh failed")
            stop.wait(5)

    threading.Thread(target=worker, daemon=True).start()
