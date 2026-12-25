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
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlmodel import SQLModel, Session, select, Field as Column

from app.db.database import get_session, engine
from app.db.models import AgentEvent, AgentProfile, ChatSession, GeneralSkill, User
from app.security.auth import get_current_user, hash_password
from app.security.encryption import encrypt_secret, decrypt_secret

router = APIRouter(prefix="/api/bluejay")

def _private_host(hostname: str) -> bool:
    """True when plain HTTP is acceptable for this Dify endpoint.

    An on-premise Dify box commonly has no certificate. Two cases are allowed:
    loopback/RFC1918 targets, and anything an operator explicitly opts into via
    BLUEJAY_DIFY_ALLOW_HTTP (enterprises often put internal servers on public
    IP ranges, which no address heuristic can recognise). Sending an API key in
    clear text to an arbitrary internet host is still refused by default.
    """
    if os.getenv("BLUEJAY_DIFY_ALLOW_HTTP", "").strip() in ("1", "true", "yes"):
        return True
    if hostname in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        parts = [int(piece) for piece in hostname.split(".")]
    except ValueError:
        return False
    if len(parts) != 4 or any(piece < 0 or piece > 255 for piece in parts):
        return False
    return (
        parts[0] == 10
        or (parts[0] == 172 and 16 <= parts[1] <= 31)
        or (parts[0] == 192 and parts[1] == 168)
    )


# On-premise Dify is frequently reachable only through the corporate proxy, and
# RC6 hardcoded trust_env=False everywhere. Operators opt in here instead of
# relying on ambient http_proxy, so a missing variable keeps the old behaviour.
def dify_client_options():
    proxy = os.getenv("BLUEJAY_DIFY_PROXY", "").strip()
    if proxy:
        return {"trust_env": False, "proxy": proxy}
    return {"trust_env": False}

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


class UserQuota(SQLModel, table=True):
    """Per-account monthly token budget; 0 means unlimited."""

    __tablename__ = "user_quota"
    tenant_id: str = Column(primary_key=True)
    user_id: str = Column(primary_key=True)
    monthly_token_limit: int = 0
    updated_at: float = 0.0


class DifyBinding(SQLModel, table=True):
    """Legacy single-app binding (kept so existing installs keep working)."""

    tenant: str = Column(primary_key=True)
    agent_id: str
    endpoint: str
    encrypted: str


class DifyApp(SQLModel, table=True):
    """One Dify workflow app = one AI employee. Several servers/apps per tenant."""

    __tablename__ = "difyapp"
    agent_id: str = Column(primary_key=True)
    tenant: str = Column(index=True)
    name: str = ""
    endpoint: str
    encrypted: str
    mode: str = "Chatflow"


def _ensure_dify_apps(db: Session) -> None:
    """Create the multi-app table on older databases and copy legacy bindings."""
    from sqlalchemy import inspect as sa_inspect

    if not sa_inspect(engine).has_table("difyapp"):
        DifyApp.__table__.create(engine, checkfirst=True)
    for binding in db.exec(select(DifyBinding)).all():
        if db.get(DifyApp, binding.agent_id):
            continue
        employee = db.get(AgentProfile, binding.agent_id)
        meta = (employee.metadata_json or {}) if employee else {}
        db.add(
            DifyApp(
                agent_id=binding.agent_id,
                tenant=binding.tenant,
                name=employee.name if employee else "Dify 应用员工",
                endpoint=binding.endpoint,
                encrypted=binding.encrypted,
                mode=meta.get("dify_mode", "Chatflow"),
            )
        )
    db.commit()


def _validate_dify_endpoint(endpoint: str) -> str:
    from urllib.parse import urlsplit

    endpoint = endpoint.strip().rstrip("/")
    parsed = urlsplit(endpoint)
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not (
            parsed.scheme == "https"
            or (parsed.scheme == "http" and _private_host(parsed.hostname))
        )
    ):
        raise HTTPException(422, "Use an HTTPS service API base URL")
    if parsed.path in ("", "/"):
        endpoint += "/v1"
    return endpoint


class DifySettings(BaseModel):
    mode: Literal["Chatflow", "Chatbot", "Agent", "Workflow", "Completion"] = "Chatflow"
    endpoint: str
    api_key: str = Field(min_length=1, max_length=2048)


DifyMode = Literal["Chatflow", "Chatbot", "Agent", "Workflow", "Completion"]


class DifyAppCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    endpoint: str
    api_key: str = Field(min_length=1, max_length=2048)
    mode: DifyMode = "Chatflow"
    description: str = ""


class DifyAppUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    endpoint: str | None = None
    api_key: str = ""
    mode: DifyMode | None = None
    description: str | None = None


def _dify_employee_metadata(mode: str, owner_id: str, existing: dict | None = None) -> dict:
    meta = dict(existing or {})
    meta.pop("hidden_from_staffdeck", None)
    meta.update(
        {
            "runtime": "dify",
            "dify_mode": mode,
            "published_to_gallery": True,
            "owner_user_id": meta.get("owner_user_id") or owner_id,
            "role_name": meta.get("role_name") or "Dify 应用员工",
            "avatar_kind": meta.get("avatar_kind") or "preset",
            "avatar_preset": meta.get("avatar_preset") or "service-orbit",
            "avatar_text": meta.get("avatar_text") or "D",
            "avatar_tone": meta.get("avatar_tone") or "teal",
            "expertise_tags": meta.get("expertise_tags") or ["Dify", "工作流"],
            "work_styles": meta.get("work_styles") or [],
            "work_modes": meta.get("work_modes") or [],
        }
    )
    return meta


@router.put("/dify")
def configure_dify(
    body: DifySettings, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    endpoint = _validate_dify_endpoint(body.endpoint)
    _ensure_dify_apps(db)
    binding = db.get(DifyBinding, user.tenant_id)
    if not binding:
        employee = AgentProfile(
            tenant_id=user.tenant_id,
            name="Dify 应用员工",
            description=f"Dify 工作流应用（{body.mode}）",
            metadata_json=_dify_employee_metadata(body.mode, user.id),
        )
        db.add(employee)
        binding = DifyBinding(tenant=user.tenant_id, agent_id=employee.id)
    else:
        employee = db.get(AgentProfile, binding.agent_id)
        if not employee or employee.tenant_id != user.tenant_id:
            raise HTTPException(409, "员工不可用")
    employee.description = f"Dify 工作流应用（{body.mode}）"
    employee.metadata_json = _dify_employee_metadata(
        body.mode, user.id, employee.metadata_json
    )
    db.add(employee)
    binding.endpoint = endpoint
    binding.encrypted = encrypt_secret(body.api_key)
    db.add(binding)
    app = db.get(DifyApp, binding.agent_id)
    if not app:
        app = DifyApp(agent_id=binding.agent_id, tenant=user.tenant_id)
    app.name = employee.name
    app.endpoint = binding.endpoint
    app.encrypted = binding.encrypted
    app.mode = body.mode
    db.add(app)
    db.commit()
    return {"agent_id": binding.agent_id}


@router.get("/dify/apps")
def list_dify_apps(user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    _ensure_dify_apps(db)
    rows = db.exec(
        select(DifyApp).where(DifyApp.tenant == user.tenant_id).order_by(DifyApp.name)
    ).all()
    apps = []
    for app in rows:
        employee = db.get(AgentProfile, app.agent_id)
        apps.append(
            {
                "agent_id": app.agent_id,
                "name": employee.name if employee else app.name,
                "endpoint": app.endpoint,
                "mode": app.mode,
                "description": employee.description if employee else "",
                "status": employee.status if employee else "missing",
            }
        )
    return {"apps": apps}


def _dify_form_fields(user_input_form) -> list[dict]:
    fields = []
    for item in user_input_form or []:
        spec = next(iter(item.values()), None) if isinstance(item, dict) else None
        if not isinstance(spec, dict):
            continue
        fields.append(
            {
                "variable": spec.get("variable") or "",
                "label": spec.get("label") or spec.get("variable") or "",
                "type": spec.get("type") or "text-input",
                "required": bool(spec.get("required")),
                "options": spec.get("options") or [],
                "default": spec.get("default") or "",
                "hint": spec.get("hint") or "",
                "placeholder": spec.get("placeholder") or "",
                "max_length": spec.get("max_length") or 48,
            }
        )
    return fields


@router.get("/dify/apps/{agent_id}/form")
def dify_app_form(
    agent_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    _ensure_dify_apps(db)
    app = db.get(DifyApp, agent_id)
    employee = db.get(AgentProfile, agent_id)
    if not app or app.tenant != user.tenant_id or not employee or employee.tenant_id != user.tenant_id:
        raise HTTPException(404, "Dify 应用不存在")
    url, key, _, _, _ = dify_config(user.tenant_id, user.id, agent_id)
    try:
        response = httpx.get(
            url + "/parameters",
            headers={"Authorization": f"Bearer {key}"},
            timeout=15,
            **dify_client_options(),
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "读取 Dify 表单参数失败") from None
    return {"agent_id": agent_id, "fields": _dify_form_fields(payload.get("user_input_form"))}


@router.post("/dify/apps")
def create_dify_app(
    body: DifyAppCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    endpoint = _validate_dify_endpoint(body.endpoint)
    _ensure_dify_apps(db)
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "请填写应用名称")
    exists = db.exec(
        select(AgentProfile).where(
            AgentProfile.tenant_id == user.tenant_id, AgentProfile.name == name
        )
    ).first()
    if exists:
        raise HTTPException(409, "已有同名员工，请换一个名称")
    employee = AgentProfile(
        tenant_id=user.tenant_id,
        name=name,
        description=body.description.strip() or f"Dify 工作流应用（{body.mode}）",
        metadata_json=_dify_employee_metadata(body.mode, user.id),
    )
    db.add(employee)
    db.flush()
    db.add(
        DifyApp(
            agent_id=employee.id,
            tenant=user.tenant_id,
            name=name,
            endpoint=endpoint,
            encrypted=encrypt_secret(body.api_key),
            mode=body.mode,
        )
    )
    db.commit()
    return {"agent_id": employee.id, "name": name}


@router.put("/dify/apps/{agent_id}")
def update_dify_app(
    agent_id: str,
    body: DifyAppUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    _ensure_dify_apps(db)
    app = db.get(DifyApp, agent_id)
    employee = db.get(AgentProfile, agent_id)
    if not app or not employee or app.tenant != user.tenant_id or employee.tenant_id != user.tenant_id:
        raise HTTPException(404, "Dify 应用不存在")
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "请填写应用名称")
        clash = db.exec(
            select(AgentProfile).where(
                AgentProfile.tenant_id == user.tenant_id,
                AgentProfile.name == name,
                AgentProfile.id != agent_id,
            )
        ).first()
        if clash:
            raise HTTPException(409, "已有同名员工，请换一个名称")
        app.name = name
        employee.name = name
    if body.endpoint is not None:
        app.endpoint = _validate_dify_endpoint(body.endpoint)
        binding = db.get(DifyBinding, user.tenant_id)
        if binding and binding.agent_id == agent_id:
            binding.endpoint = app.endpoint
            db.add(binding)
    if body.api_key:
        app.encrypted = encrypt_secret(body.api_key)
        binding = db.get(DifyBinding, user.tenant_id)
        if binding and binding.agent_id == agent_id:
            binding.encrypted = app.encrypted
            db.add(binding)
    if body.mode is not None:
        app.mode = body.mode
        employee.metadata_json = _dify_employee_metadata(
            body.mode, user.id, employee.metadata_json
        )
    if body.description is not None:
        employee.description = body.description.strip() or f"Dify 工作流应用（{app.mode}）"
    db.add(app)
    db.add(employee)
    db.commit()
    return {"agent_id": agent_id}


@router.delete("/dify/apps/{agent_id}")
def delete_dify_app(
    agent_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    _ensure_dify_apps(db)
    app = db.get(DifyApp, agent_id)
    employee = db.get(AgentProfile, agent_id)
    if not app or app.tenant != user.tenant_id:
        raise HTTPException(404, "Dify 应用不存在")
    db.delete(app)
    binding = db.get(DifyBinding, user.tenant_id)
    if binding and binding.agent_id == agent_id:
        db.delete(binding)
    if employee and employee.tenant_id == user.tenant_id:
        employee.status = "inactive"
        db.add(employee)
    db.commit()
    return {"ok": True}


@router.get("/dify/info")
def dify_info(user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    _ensure_dify_apps(db)
    legacy = db.get(DifyBinding, user.tenant_id)
    apps = db.exec(
        select(DifyApp).where(DifyApp.tenant == user.tenant_id).order_by(DifyApp.name)
    ).all()
    listed = []
    for app in apps:
        employee = db.get(AgentProfile, app.agent_id)
        if not employee or employee.tenant_id != user.tenant_id or employee.status != "active":
            continue
        listed.append(
            {
                "agent_id": app.agent_id,
                "name": employee.name,
                "mode": app.mode,
                "endpoint": app.endpoint,
            }
        )
    if not listed:
        return {"configured": False, "agent_id": "", "name": "", "mode": "", "endpoint": "", "apps": []}
    chosen = next(
        (item for item in listed if legacy and item["agent_id"] == legacy.agent_id),
        listed[0],
    )
    return {"configured": True, **chosen, "apps": listed}


class DifyInput(BaseModel):
    query: str = Field(min_length=1, max_length=32000)
    inputs: dict = Field(default_factory=dict)
    conversation: str = ""
    attachment: str = ""
    agent_id: str = ""


def dify_config(tenant, owner, agent_id=""):
    with Session(engine) as db:
        _ensure_dify_apps(db)
        app = db.get(DifyApp, agent_id) if agent_id else None
        if app is not None and app.tenant != tenant:
            app = None
        if app is None and not agent_id:
            binding = db.get(DifyBinding, tenant)
            if binding:
                app = db.get(DifyApp, binding.agent_id)
            if app is None:
                app = db.exec(
                    select(DifyApp)
                    .where(DifyApp.tenant == tenant)
                    .order_by(DifyApp.name)
                ).first()
        if app is None or app.tenant != tenant:
            raise ValueError("Configure an active Dify employee")
        employee = db.get(AgentProfile, app.agent_id)
        if not employee or employee.tenant_id != tenant or employee.status != "active":
            raise ValueError("Configure an active Dify employee")
        url = app.endpoint
        key = decrypt_secret(app.encrypted)
        mode = (employee.metadata_json or {}).get("dify_mode") or app.mode or "Chatflow"
        selected_agent = app.agent_id
        owner_row = db.get(User, owner)
        owner_username = (getattr(owner_row, "username", "") or "").strip() if owner_row else ""
    identity = (
        f"bluejay-{owner_username}"
        if owner_username
        else hashlib.sha256(json.dumps([tenant, owner]).encode()).hexdigest()
    )
    scope = hashlib.sha256(
        json.dumps([identity, selected_agent, url, key, mode]).encode()
    ).hexdigest()
    return url, key, identity, mode, scope


def seal(scope, kind, value):
    ttl = 3600
    if kind == "conversation":
        ttl = int(os.environ.get("BLUEJAY_DIFY_CONVERSATION_TTL", str(30 * 24 * 3600)))
    return encrypt_secret(json.dumps([scope, kind, int(time.time()) + ttl, value]))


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


def _dify_error_message(url, key, status, raw):
    """Turn Dify HTTP errors into an actionable message for the chat user."""
    try:
        parsed = json.loads(raw)
        detail = parsed.get("message") or parsed.get("code") or ""
    except Exception:
        detail = raw.decode("utf-8", "ignore")[:200]
    if status == 401:
        return "Dify API Key 无效或已失效，请在管理端「Dify 应用」中更新该应用的 API Key。"
    if status == 400 and "required in input form" in detail:
        hint = ""
        try:
            resp = httpx.get(
                url + "/parameters",
                headers={"Authorization": f"Bearer {key}"},
                timeout=15,
                **dify_client_options(),
            )
            form = resp.json().get("user_input_form") or []
            parts = []
            example = {}
            for item in form:
                spec = next(iter(item.values()), None) if isinstance(item, dict) else None
                if not isinstance(spec, dict) or not spec.get("required"):
                    continue
                label = spec.get("label") or spec.get("variable")
                variable = spec.get("variable") or ""
                options = spec.get("options") or []
                text = f"{label}（{variable}" + (
                    f"：{' / '.join(str(o) for o in options)}" if options else ""
                ) + "）"
                parts.append(text)
                if variable:
                    example[variable] = options[0] if options else ""
            if parts:
                hint = "必填参数：" + "；".join(parts) + "。"
                if example:
                    hint += "示例表单 JSON：" + json.dumps(example, ensure_ascii=False)
        except Exception:
            hint = ""
        return (
            (hint + " " if hint else "")
            + "请在对话页右下角「应用员工 → RC5 兼容应用」填写表单参数 JSON 后重新发送。"
        ).strip()
    return f"Dify 返回错误（HTTP {status}）：{detail or '未知错误'}"


def dify(tenant, owner, body, extra=None, agent_id=""):
    url, key, identity, mode, scope = dify_config(
        tenant, owner, agent_id or getattr(body, "agent_id", "") or ""
    )
    payload = dict(inputs=body.inputs.copy(), response_mode="streaming", user=identity)
    if mode in ("Workflow", "Completion"):
        route = "/workflows/run" if mode == "Workflow" else "/completion-messages"
        payload["inputs"].setdefault("query", body.query)
    else:
        route = "/chat-messages"
        payload["query"] = body.query
        if body.conversation:
            try:
                payload["conversation_id"] = unseal(scope, "conversation", body.conversation)
            except ValueError:
                # Tickets expire after an hour. An older session should open a new
                # Dify conversation rather than failing the whole turn.
                pass
    if body.attachment:
        file = unseal(scope, "upload", body.attachment)
        payload["files"] = [file]
        if mode == "Workflow":
            payload["inputs"].setdefault("file", file)
    for attempt in range(2):
        with httpx.stream(
            "POST",
            url + route,
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            timeout=90,
            **dify_client_options(),
        ) as response:
            if response.status_code >= 400:
                raw = response.read()
                if (
                    attempt == 0
                    and payload.get("conversation_id")
                    and (
                        response.status_code == 404
                        or b"Conversation Not Exists" in raw
                    )
                ):
                    # The Dify end-user identifier may have changed (for example
                    # from a hash to bluejay-<username>); start a new conversation
                    # instead of failing the turn.
                    payload.pop("conversation_id", None)
                    continue
                raise ValueError(_dify_error_message(url, key, response.status_code, raw))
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
                    if extra is not None:
                        usage = (data.get("metadata") or {}).get("usage")
                        if isinstance(usage, dict) and any(
                            k in usage for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                        ):
                            extra["usage"] = usage
                    return
                elif event == "error":
                    raise ValueError(f"Dify 执行失败：{data.get('message') or '请稍后重试'}")
            raise ValueError("Incomplete Dify stream")


@router.post("/dify/upload")
def upload(
    file: UploadFile,
    agent_id: str = Form(""),
    user: User = Depends(get_current_user),
):
    content = file.file.read(10 * 1024 * 1024 + 1)
    if not content or len(content) > 10 * 1024 * 1024:
        raise HTTPException(413)
    try:
        url, key, identity, mode, scope = dify_config(user.tenant_id, user.id, agent_id)
        result = (
            httpx.post(
                url + "/files/upload",
                headers={"Authorization": f"Bearer {key}"},
                data={"user": identity},
                files={
                    "file": (Path(file.filename or "document.txt").name, content, file.content_type)
                },
                timeout=60,
                **dify_client_options(),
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
    agent_id: str = ""


@router.post("/dify/download")
def download(body: Download, user: User = Depends(get_current_user)):
    from urllib.parse import urljoin, urlsplit

    try:
        url, _, _, _, scope = dify_config(user.tenant_id, user.id, body.agent_id)
        target = urljoin(url, unseal(scope, "download", body.ticket))
        dest = urlsplit(target)
        base = urlsplit(url)
        if (dest.scheme, dest.netloc) != (base.scheme, base.netloc) or not dest.path.startswith(
            "/files/"
        ):
            raise ValueError()
        with httpx.stream("GET", target, timeout=30, **dify_client_options()) as response:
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
        except ValueError as exc:
            yield json.dumps({"error": str(exc) or "Dify 服务未配置、会话过期或请求未完成"}, ensure_ascii=False) + "\n"
        except httpx.HTTPError:
            yield '{"error":"Dify 服务未配置、会话过期或请求未完成"}\n'

    return StreamingResponse(events(), media_type="application/x-ndjson")


@router.get("/qcs-proxy/{path:path}")
def qcs_proxy(path: str, request: Request):
    """Forward signed QCS attachment URLs so the browser only talks to Bluejay."""
    base = os.getenv("BLUEJAY_QCS_GATEWAY_URL", "http://host.docker.internal:8000").rstrip("/")
    client = httpx.Client(timeout=120, trust_env=False)
    upstream_request = client.build_request(
        "GET", f"{base}/{path}", params=dict(request.query_params)
    )
    try:
        upstream = client.send(upstream_request, stream=True)
    except httpx.HTTPError:
        client.close()
        raise HTTPException(502, "QCS gateway unavailable") from None
    if upstream.status_code >= 400:
        status_code = upstream.status_code
        upstream.close()
        client.close()
        raise HTTPException(status_code, "QCS gateway error")

    def stream_body():
        try:
            for chunk in upstream.iter_bytes():
                yield chunk
        finally:
            upstream.close()
            client.close()

    headers = {}
    for name in ("content-type", "content-length", "cache-control", "content-disposition"):
        value = upstream.headers.get(name)
        if value:
            headers[name] = value
    return StreamingResponse(
        stream_body(),
        status_code=upstream.status_code,
        headers=headers,
        media_type=upstream.headers.get("content-type"),
    )


def _ensure_user_quota_table(db: Session) -> None:
    from sqlalchemy import inspect as sa_inspect

    if not sa_inspect(engine).has_table("user_quota"):
        UserQuota.__table__.create(engine, checkfirst=True)


def _month_start():
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=None)


def monthly_token_usage(db: Session, tenant_id: str, user_id: str) -> int:
    rows = db.exec(
        select(AgentEvent.payload_json)
        .join(ChatSession, ChatSession.id == AgentEvent.session_id)
        .where(
            AgentEvent.tenant_id == tenant_id,
            AgentEvent.event_type == "llm_call_finished",
            AgentEvent.created_at >= _month_start(),
            ChatSession.tenant_id == tenant_id,
            ChatSession.user_id == user_id,
        )
    ).all()
    total = 0
    for data in rows:
        if not isinstance(data, dict) or data.get("status", "success") != "success":
            continue
        tokens = data.get("total_tokens")
        if tokens is None:
            inp = data.get("input_tokens")
            out = data.get("output_tokens")
            tokens = (inp if isinstance(inp, int) else 0) + (out if isinstance(out, int) else 0)
        if isinstance(tokens, (int, float)):
            total += int(tokens)
    return total


def check_user_token_quota(db: Session, tenant_id: str, user: User) -> None:
    """Raise 429 when a member has exhausted their monthly token budget."""
    if getattr(user, "role", "member") == "admin":
        return
    _ensure_user_quota_table(db)
    quota = db.get(UserQuota, (tenant_id, user.id))
    if not quota or not quota.monthly_token_limit or quota.monthly_token_limit <= 0:
        return
    used = monthly_token_usage(db, tenant_id, user.id)
    if used >= quota.monthly_token_limit:
        raise HTTPException(
            status_code=429,
            detail=f"本月 token 配额已用完（已用 {used} / 限额 {quota.monthly_token_limit}），请联系管理员调整限额。",
        )


class AccountVisibilityBody(BaseModel):
    hidden_agent_ids: list[str] = Field(default_factory=list)


class AccountQuotaBody(BaseModel):
    monthly_token_limit: int = Field(ge=0, le=1_000_000_000)


class AccountResetPasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)


def _require_tenant_account(db: Session, user: User, user_id: str) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    target = db.get(User, user_id)
    if not target or target.tenant_id != user.tenant_id:
        raise HTTPException(404, "Account not found")
    return target


@router.get("/accounts/{user_id}/permissions")
def account_permissions(
    user_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    target = _require_tenant_account(db, user, user_id)
    _ensure_user_quota_table(db)
    quota = db.get(UserQuota, (user.tenant_id, target.id))
    agents = db.exec(
        select(AgentProfile)
        .where(AgentProfile.tenant_id == user.tenant_id, AgentProfile.status != "deleted")
        .order_by(AgentProfile.is_overall.desc(), AgentProfile.name)
    ).all()
    items = []
    hidden_ids = []
    for agent in agents:
        meta = agent.metadata_json or {}
        hidden = target.id in (meta.get("hidden_user_ids") or [])
        if hidden:
            hidden_ids.append(agent.id)
        items.append(
            {
                "id": agent.id,
                "name": agent.name,
                "status": agent.status,
                "is_dify": meta.get("runtime") == "dify",
                "hidden": hidden,
            }
        )
    return {
        "user_id": target.id,
        "username": target.username,
        "display_name": target.display_name,
        "role": target.role,
        "hidden_agent_ids": hidden_ids,
        "token_limit": quota.monthly_token_limit if quota else 0,
        "used_tokens": monthly_token_usage(db, user.tenant_id, target.id),
        "agents": items,
    }


@router.put("/accounts/{user_id}/visibility")
def account_visibility(
    user_id: str,
    body: AccountVisibilityBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    target = _require_tenant_account(db, user, user_id)
    hidden = set(body.hidden_agent_ids)
    agents = db.exec(
        select(AgentProfile).where(
            AgentProfile.tenant_id == user.tenant_id, AgentProfile.status != "deleted"
        )
    ).all()
    for agent in agents:
        meta = dict(agent.metadata_json or {})
        current = [uid for uid in (meta.get("hidden_user_ids") or []) if uid != target.id]
        if agent.id in hidden:
            current.append(target.id)
        if current:
            meta["hidden_user_ids"] = current
        else:
            meta.pop("hidden_user_ids", None)
        agent.metadata_json = meta
        db.add(agent)
    db.commit()
    return {"ok": True, "hidden_agent_ids": sorted(hidden)}


@router.put("/accounts/{user_id}/quota")
def account_quota(
    user_id: str,
    body: AccountQuotaBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    target = _require_tenant_account(db, user, user_id)
    _ensure_user_quota_table(db)
    quota = db.get(UserQuota, (user.tenant_id, target.id))
    if not quota:
        quota = UserQuota(tenant_id=user.tenant_id, user_id=target.id)
    quota.monthly_token_limit = body.monthly_token_limit
    quota.updated_at = time.time()
    db.add(quota)
    db.commit()
    return {
        "ok": True,
        "token_limit": quota.monthly_token_limit,
        "used_tokens": monthly_token_usage(db, user.tenant_id, target.id),
    }


@router.post("/accounts/{user_id}/reset-password")
def account_reset_password(
    user_id: str,
    body: AccountResetPasswordBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    target = _require_tenant_account(db, user, user_id)
    password = body.password.strip()
    if not password:
        raise HTTPException(422, "密码不能为空")
    target.password_hash = hash_password(password)
    from datetime import datetime as _dt
    target.updated_at = _dt.utcnow()
    db.add(target)
    db.commit()
    return {"ok": True}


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
