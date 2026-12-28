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
from app.bluejay_trust import verify as internal_verify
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

from app import bluejay_accounts as accounts, bluejay_dify as applications, bluejay_adapter

router = APIRouter(prefix="/api/bluejay")
router.include_router(accounts.router)
router.include_router(applications.router)
router.include_router(bluejay_adapter.router)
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


class DifyApp(SQLModel, table=True):
    """Compatible with the six-column field patch. Employee status stays authoritative."""

    agent_id: str = Column(primary_key=True)
    tenant: str = Column(index=True)
    name: str
    endpoint: str
    encrypted: str
    mode: str = "Chatflow"


def _legacy_problem(db, binding, employee, current, *, allow_inactive=False):
    from app.bluejay_catalog import CatalogApp

    if not employee or employee.tenant_id != binding.tenant:
        return "员工缺失或租户不匹配，请核对原绑定"
    if employee.status != "active" and not (allow_inactive and employee.status == "inactive"):
        return "员工已停用，保留原记录"
    if (employee.metadata_json or {}).get("runtime") != "dify":
        return "员工类型不匹配，请核对原绑定"
    if db.exec(select(CatalogApp.id).where(
        CatalogApp.tenant == binding.tenant, CatalogApp.employee == employee.id
    )).first():
        return "员工已关联受管应用，请核对归属"
    if current and current.tenant != binding.tenant:
        return "应用归属冲突，请核对原绑定"
    try:
        key = decrypt_secret(binding.encrypted)
        if not key:
            return "原绑定缺少凭据"
        if current and (
            current.endpoint != binding.endpoint
            or current.mode != employee.metadata_json.get("dify_mode", "Chatflow")
            or decrypt_secret(current.encrypted) != key
        ):
            return "旧绑定与现场应用不一致，请核对地址、模式和凭据"
    except ValueError:
        return "凭据无法解密，请核对部署密钥"
    return ""


def migrate_legacy_dify(db):
    """Insert missing bindings only. Never update a field application on restart."""
    from sqlalchemy.exc import IntegrityError

    problems = {}
    for binding in db.exec(select(DifyBinding)).all():
        employee = db.get(AgentProfile, binding.agent_id)
        current = db.get(DifyApp, binding.agent_id)
        reason = _legacy_problem(db, binding, employee, current)
        if reason:
            problems[binding.tenant] = reason
        elif current is None:
            try:
                with db.begin_nested():
                    db.add(DifyApp(
                        tenant=binding.tenant, agent_id=employee.id, name=employee.name,
                        mode=employee.metadata_json.get("dify_mode", "Chatflow"),
                        endpoint=binding.endpoint, encrypted=binding.encrypted,
                    ))
                    db.flush()
            except IntegrityError:
                if db.get(DifyApp, binding.agent_id) is None:
                    raise
                problems[binding.tenant] = "应用已被其他进程创建，请重新核对"
    return problems


@router.get("/catalog/admin/dify-inventory")
def dify_inventory(user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    legacy = db.get(DifyBinding, user.tenant_id)
    issue = ""
    if legacy:
        issue = _legacy_problem(db, legacy, db.get(AgentProfile, legacy.agent_id),
                                db.get(DifyApp, legacy.agent_id))
    apps = []
    for app in db.exec(select(DifyApp).where(DifyApp.tenant == user.tenant_id).order_by(DifyApp.agent_id)):
        employee = db.get(AgentProfile, app.agent_id)
        matched = bool(employee and employee.tenant_id == user.tenant_id
                       and (employee.metadata_json or {}).get("runtime") == "dify")
        apps.append({
            "agent_id": app.agent_id, "name": app.name, "mode": app.mode,
            "employee_status": employee.status if matched else "unmatched",
            "legacy": bool(legacy and legacy.agent_id == app.agent_id),
        })
    return {"apps": apps, "migration_issue": issue}


class DifyConflictBackup(SQLModel, table=True):
    id: str = Column(primary_key=True, default_factory=lambda: uuid4().hex)
    tenant: str
    agent_id: str
    actor: str
    created: float = Column(default_factory=time.time)
    encrypted: str


@router.post("/catalog/admin/dify-inventory/{aid}/use-field")
def resolve_dify_conflict(aid: str, user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    from app.bluejay_catalog import audit
    if user.role != "admin":
        raise HTTPException(403, "仅管理员可核对绑定")
    old = db.get(DifyBinding, user.tenant_id)
    app = db.get(DifyApp, aid)
    row = db.get(AgentProfile, aid)
    if not old or old.agent_id != aid or not app or app.tenant != user.tenant_id:
        raise HTTPException(404, "未找到同租户绑定")
    problem = _legacy_problem(db, old, row, app, allow_inactive=True)
    if not problem.startswith("旧绑定与现场应用不一致"):
        raise HTTPException(409, problem or "绑定已经一致")
    if not decrypt_secret(app.encrypted) or app.mode not in ("Workflow","Completion","Chatflow","Chatbot","Agent"):
        raise HTTPException(409,"现场应用配置不完整")
    _validate_dify_endpoint(app.endpoint)
    backup = DifyConflictBackup(tenant=user.tenant_id, actor=user.id, agent_id=aid,
        encrypted=encrypt_secret(json.dumps([old.endpoint,old.encrypted,row.metadata_json.get("dify_mode","Chatflow")])))
    db.add(backup)
    old.endpoint, old.encrypted = app.endpoint, app.encrypted
    row.metadata_json = {**row.metadata_json,"dify_mode":app.mode}
    db.add_all([old,row])
    audit(db,user,aid,"use-field:"+backup.id)
    db.commit()
    return {"ok":True}


class DifySettings(BaseModel):
    mode: Literal["Chatflow", "Chatbot", "Agent", "Workflow", "Completion"] = "Chatflow"
    endpoint: str
    api_key: str = Field(min_length=1, max_length=2048)


@router.put("/dify")
def configure_dify(
    body: DifySettings, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    _validate_dify_endpoint(body.endpoint)
    return _save_legacy_dify(db,user,body)


def _validate_dify_endpoint(endpoint):
    from urllib.parse import urlsplit

    try:
        url = urlsplit(endpoint)
        origin = f"{url.scheme}://{url.netloc.lower()}"
        allowed = {v.strip().lower().rstrip("/") for v in os.getenv("BLUEJAY_DIFY_HTTP_ORIGINS", "").split(",")}
        if (url.hostname and url.port != 0 and url.username is None and not url.query and not url.fragment
                and not re.search(r"[\s\\\x00-\x1f]", endpoint) and "%" not in url.netloc
                and (url.scheme == "https" or (url.scheme == "http" and
                     (url.hostname in ("localhost", "127.0.0.1") or origin in allowed)))):
            return
    except ValueError:
        pass
    raise HTTPException(422, "请使用 HTTPS 或由运维明确登记的 HTTP 服务地址")


def _file_target(base, ref):
    from urllib.parse import urljoin, urlsplit

    if not isinstance(ref, str) or ref.startswith("//") or re.search(r"[\s\\\x00-\x1f]", ref):
        raise ValueError()
    src, dest = urlsplit(base), urlsplit(ref)
    if (dest.fragment or not re.fullmatch(r"/files/[a-zA-Z0-9_./~-]+", dest.path)
            or any(p in ("", ".", "..") for p in dest.path.split("/")[2:])
            or ((dest.scheme or dest.netloc) and (dest.scheme, dest.netloc) != (src.scheme, src.netloc))):
        raise ValueError()
    return urljoin(base, ref)


def _answer_files(text, aid, scope):
    gateway = os.getenv("BLUEJAY_ATTACHMENT_GATEWAY_URL", "").strip().rstrip("/")
    if not gateway:
        return text
    _validate_dify_endpoint(gateway)

    def replace(match):
        marker, ref = match.groups()
        try:
            target = _file_target(gateway, ref)
        except ValueError:
            raise HTTPException(422, "附件地址未登记") from None
        ticket = seal(scope, "gateway", target)
        return f"{marker}(/bluejay-gateway/{aid}/{ticket})"

    return re.sub(r"(!?\[[^\]\n]*\])\(((?:https?://[^/()\s]+)?/files/[^()\s]+)\)", replace, text)


def _save_legacy_dify(db,user,body):
    binding = db.get(DifyBinding, user.tenant_id)
    if binding and db.get(applications.Policy, binding.agent_id):
        raise HTTPException(409, "请通过受管应用配置修改此绑定")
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
        problem = _legacy_problem(db, binding, employee, db.get(DifyApp, binding.agent_id))
        if problem:
            raise HTTPException(409, problem)
    employee.description = body.mode
    employee.metadata_json = {**employee.metadata_json, "dify_mode": body.mode}
    db.add(employee)
    binding.endpoint = body.endpoint.rstrip("/")
    binding.encrypted = encrypt_secret(body.api_key)
    current = db.get(DifyApp, employee.id)
    if current is None:
        current = DifyApp(tenant=user.tenant_id, agent_id=employee.id, name=employee.name)
    current.endpoint = binding.endpoint
    current.encrypted = binding.encrypted
    current.mode = body.mode
    db.add(current)
    db.add(binding)
    db.commit()
    return {"agent_id": binding.agent_id}


class DifyInput(BaseModel):
    agent_id: str = ""
    query: str = Field(min_length=1, max_length=32000)
    inputs: dict = Field(default_factory=dict)
    conversation: str = ""
    attachment: str = ""


def dify_config(tenant, owner, aid="", *, charge=False):
    with Session(engine) as db:
        user = db.get(User,owner)
        if not user or user.tenant_id!=tenant:
            raise HTTPException(403,"账号不可用")
        a,key,identity,scope,policy,_ = applications.resolve(db,user,aid,charge=charge)
        ticket = applications.delegate(user,a.agent_id,scope,policy.operation) if policy and policy.operation else None
        return a.endpoint,key,identity,a.mode,scope,a.agent_id,ticket


def seal(scope, kind, value):
    ttl = 3600
    if kind == "conversation":
        configured = os.getenv("BLUEJAY_DIFY_CONVERSATION_TTL", "")
        if re.fullmatch(r"[0-9]{1,7}", configured) and 1 <= int(configured) <= 30 * 86400:
            ttl = int(configured)
    return encrypt_secret(json.dumps([scope, kind, int(time.time()) + ttl, value]))


def unseal(scope, kind, value):
    saved, purpose, expires, data = json.loads(decrypt_secret(value))
    if saved != scope or purpose != kind:
        raise HTTPException(403,"票据不属于当前用户、应用或授权范围")
    if expires < time.time():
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
    url, key, identity, mode, scope, aid, token = dify_config(tenant, owner, body.agent_id,charge=True)
    payload = dict(inputs=body.inputs.copy(), response_mode="streaming", user=identity)
    if any(not isinstance(v,(str,int,float,bool)) for v in body.inputs.values()):
        raise HTTPException(422,"应用参数仅接受表单值")
    if any(k in body.inputs for k in ("bluejay_delegate","file","query")):
        raise HTTPException(422,"不能覆盖系统输入")
    if token:
        payload["inputs"]["bluejay_delegate"]=token
    if mode in ("Workflow", "Completion"):
        route = "/workflows/run" if mode == "Workflow" else "/completion-messages"
        payload["inputs"].setdefault("query", body.query)
    else:
        route = "/chat-messages"
        payload["query"] = body.query
        if body.conversation:
            try:
                payload["conversation_id"] = unseal(scope, "conversation", body.conversation)
            except ValueError as exc:
                if str(exc)!="关联已过期" or extra is None:
                    raise HTTPException(422,"会话票据无效") from None
                extra["notice"]="远端会话已过期，已新建会话，本地历史保留。"
    if body.attachment:
        try:
            file = unseal(scope, "upload", body.attachment)
        except ValueError:
            raise HTTPException(422, "附件票据已失效，请重新上传") from None
        payload["files"] = [file]
        if mode == "Workflow":
            payload["inputs"].setdefault("file", file)
    applications.validate_inputs(applications.parameters(url, key), body.inputs)
    if dify_config(tenant, owner, aid)[4] != scope:
        raise HTTPException(403, "应用授权发生变化")
    meter = accounts.reserve(tenant, owner, "dify", aid,bind=engine)
    usage = {}
    try:
        chunks=_stream_dify(url, route, key, payload, mode, scope, extra, usage)
        # Check the complete response: credentials, links and signed URLs may span SSE fragments.
        pieces=[]
        size=0
        for chunk in chunks:
            size+=len(chunk.encode())
            if size>8*1024*1024:
                raise HTTPException(413,"应用回答超过 8 MB")
            pieces.append(chunk)
        text="".join(pieces)
        if (token and token in text) or key in text or dify_config(tenant,owner,aid)[4]!=scope:
            raise HTTPException(403,"应用授权发生变化或返回了敏感内容")
        text = _answer_files(text, aid, scope)
        if re.search(r"(?i)https?://|(?:^|[\s(])/files/",text):
            raise HTTPException(422,"应用返回未登记链接，请改用文件输出")
        yield text
    finally:
        accounts.settle(meter, usage, bind=engine)


def _stream_dify(url, route, key, payload, mode, scope, extra, usage):
    with httpx.stream(
        "POST",
        url + route,
        headers={"Authorization": f"Bearer {key}"},
        json=payload,
        timeout=90,
        trust_env=False, proxy=applications.dify_proxy(), verify=internal_verify(),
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
                usage["total_tokens"] = result.get("total_tokens")
                outputs = result.get("outputs", {})
                yield json.dumps(_workflow_output(outputs, scope, extra), ensure_ascii=False)
                return
            elif event == "message_end":
                usage.update((data.get("metadata") or {}).get("usage") or {})
                return
            elif event == "error":
                raise HTTPException(502,"应用报告业务错误，请检查工作流运行记录")
    raise ValueError("Incomplete Dify stream")


from fastapi import UploadFile, Response


@router.post("/dify/upload")
def upload(file: UploadFile, user: User = Depends(get_current_user), agent_id: str=""):
    content = file.file.read(10 * 1024 * 1024 + 1)
    if not content or len(content) > 10 * 1024 * 1024:
        raise HTTPException(413)
    try:
        url, key, identity, mode, scope, _, _ = dify_config(user.tenant_id, user.id,agent_id,charge=True)
        result = (
            httpx.post(
                url + "/files/upload",
                headers={"Authorization": f"Bearer {key}"},
                data={"user": identity},
                files={
                    "file": (Path(file.filename or "document.txt").name, content, file.content_type)
                },
                timeout=60,
                trust_env=False, proxy=applications.dify_proxy(), verify=internal_verify(),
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
    gateway: bool = False


@router.post("/dify/download")
def download(body: Download, user: User = Depends(get_current_user)):
    try:
        url, _, _, _, scope, _, _ = dify_config(user.tenant_id, user.id,body.agent_id)
        if body.gateway:
            url = os.getenv("BLUEJAY_ATTACHMENT_GATEWAY_URL", "").strip().rstrip("/")
            _validate_dify_endpoint(url)
        ref = unseal(scope, "gateway" if body.gateway else "download", body.ticket)
        target = _file_target(url, ref)
        with httpx.stream("GET", target, timeout=30, trust_env=False, proxy=applications.dify_proxy(), verify=internal_verify()) as response:
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_bytes():
                content.extend(chunk)
                if len(content) > 20 * 1024 * 1024:
                    raise HTTPException(413)
            if dify_config(user.tenant_id, user.id, body.agent_id)[4] != scope:
                raise HTTPException(403, "附件授权已变化")
            media = response.headers.get("content-type", "").split(";")[0].lower()
            if not body.gateway or media not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
                media = "application/octet-stream"
            return Response(
                bytes(content),
                media_type=media,
                headers={"Content-Disposition": "attachment", "Cache-Control": "no-store"},
            )
    except (ValueError, httpx.HTTPError):
        raise HTTPException(422, "文件不可用") from None


@router.post("/dify")
def chat(body: DifyInput, user: User = Depends(get_current_user)):
    dify_config(user.tenant_id,user.id,body.agent_id,charge=True)
    def events():
        try:
            extra = {}
            for chunk in dify(user.tenant_id, user.id, body, extra):
                yield json.dumps({"delta": chunk}) + "\n"
            yield json.dumps({"done": True, **extra}) + "\n"
        except HTTPException as exc:
            yield json.dumps({"error":str(exc.detail)}) + "\n"
        except httpx.HTTPStatusError as exc:
            yield json.dumps({"error": applications.failure_message(exc)}) + "\n"
        except (ValueError,TypeError,httpx.HTTPError):
            yield '{"error":"响应中断或票据无效，请核对运行记录后再试"}\n'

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
