"""Dify application registry and per-request delegation. Secrets never leave the server."""

import hashlib
import json
import math
import os
import secrets
import time
from typing import Literal
from uuid import uuid4

import httpx
from app.bluejay_trust import verify as internal_verify
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, Column
from sqlmodel import Field as Col
from sqlmodel import Session, SQLModel, select

from app import bluejay_accounts as accounts
from app.bluejay_catalog import allowed, audit, safe_url
from app.db.database import get_session
from app.db.models import AgentProfile, User
from app.security.auth import get_current_user
from app.security.encryption import decrypt_secret, encrypt_secret
from app.security.permissions import ensure_tenant_admin

router = APIRouter(prefix="/dify")
actor = Depends(get_current_user)
session = Depends(get_session)


class Server(SQLModel, table=True):
    __tablename__ = "bluejay_dify_server"
    id: str = Col(primary_key=True, default_factory=lambda: uuid4().hex)
    tenant: str = Col(index=True)
    name: str
    endpoint: str


class Policy(SQLModel, table=True):
    __tablename__ = "bluejay_dify_policy"
    agent_id: str = Col(primary_key=True)
    tenant: str
    server: str
    revision: int = 1
    audience: list = Col(sa_column=Column(JSON))
    operation: str = ""
    scopes: dict = Col(sa_column=Column(JSON))


class Registration(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    endpoint: str = Field(max_length=500)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    server: str
    mode: Literal["Chatflow", "Chatbot", "Agent", "Workflow", "Completion"]
    api_key: str = Field(default="", max_length=2048)
    audience: list[str] = Field(min_length=1, max_length=500)
    operation: str = Field(default="", pattern=r"^[a-zA-Z0-9_.-]{0,80}$")
    scopes: dict[str, list[str]] = Field(default_factory=dict, max_length=500)
    enabled: bool = True
    revision: int = 0


def profile(tenant, operation):
    config = json.loads(os.getenv("BLUEJAY_READONLY_QUERIES", "{}")).get(tenant, {}).get(operation)
    if not config or config.get("readonly") is not True:
        raise HTTPException(403, "未登记只读查询")
    return config


@router.post("/servers")
def register(body: Registration, user: User = actor, db: Session = session):
    from app.bluejay import _validate_dify_endpoint

    ensure_tenant_admin(user.tenant_id, user)
    endpoint = body.endpoint.strip().rstrip("/")
    _validate_dify_endpoint(endpoint)
    row = Server(tenant=user.tenant_id, name=body.name, endpoint=endpoint)
    db.add(row)
    audit(db, user, row.id, "register-server")
    db.commit()
    return {"id": row.id}


def owned(db, user, aid):
    from app.bluejay import DifyApp

    a = db.get(DifyApp, aid)
    employee = db.get(AgentProfile, aid)
    p = db.get(Policy, aid)
    if (
        not a
        or not employee
        or a.tenant != user.tenant_id
        or employee.tenant_id != user.tenant_id
        or (p and p.tenant != user.tenant_id)
        or (employee.metadata_json or {}).get("runtime") != "dify"
        or employee.metadata_json.get("catalog_id")
    ):
        raise HTTPException(404, "应用不存在")
    return a, employee, p


@router.get("/registry")
def registry(user: User = actor, db: Session = session):
    from app.bluejay import DifyApp

    ensure_tenant_admin(user.tenant_id, user)
    servers = db.exec(select(Server).where(Server.tenant == user.tenant_id)).all()
    rows = []
    for a in db.exec(select(DifyApp).where(DifyApp.tenant == user.tenant_id)):
        try:
            _, employee, p = owned(db, user, a.agent_id)
        except HTTPException:
            continue
        rows.append(
            dict(
                agent_id=a.agent_id,
                name=a.name,
                mode=a.mode,
                endpoint=a.endpoint,
                server=p.server if p else "",
                enabled=employee.status == "active",
                revision=p.revision if p else 0,
                audience=p.audience if p else ["*"],
                operation=p.operation if p else "",
                scopes=p.scopes if p else {},
            )
        )
    return {"apps": rows, "servers": servers}


@router.post("/apps")
@router.put("/apps/{aid}")
def save(body: Settings, aid: str = "", user: User = actor, db: Session = session):
    from app.bluejay import DifyApp, DifyBinding, _legacy_problem

    ensure_tenant_admin(user.tenant_id, user)
    server = db.get(Server, body.server)
    if not server or server.tenant != user.tenant_id:
        raise HTTPException(404, "请选择本租户已登记的服务")
    if any(x != "*" and not x.startswith(("user:", "dept:")) for x in body.audience):
        raise HTTPException(422, "范围应为 user:工号 或 dept:部门")
    if body.operation:
        profile(user.tenant_id, body.operation)
        if not body.scopes or any(
            not k.startswith(("user:", "dept:"))
            or not v
            or any(not s.strip() or s == "*" for s in v)
            for k, v in body.scopes.items()
        ):
            raise HTTPException(422, "分权应用需要明确的工号或部门范围")
    elif body.scopes:
        raise HTTPException(422, "共享模式不接受分权配置")
    old = db.get(DifyBinding, user.tenant_id)
    if aid:
        a, employee, p = owned(db, user, aid)
        if (
            old
            and old.agent_id == aid
            and _legacy_problem(db, old, employee, a, allow_inactive=True)
        ):
            raise HTTPException(409, "请先核对旧绑定")
        if (p.revision if p else 0) != body.revision:
            raise HTTPException(409, "应用已变更，请刷新")
        if server.endpoint != a.endpoint and not body.api_key:
            raise HTTPException(422, "更换服务须重新输入密钥")
    else:
        if not body.api_key:
            raise HTTPException(422, "新应用需要密钥")
        employee = AgentProfile(
            tenant_id=user.tenant_id,
            name=body.name + " · " + uuid4().hex[:8],
            metadata_json={
                "runtime": "dify",
                "hidden_from_staffdeck": True,
                "owner_user_id": user.id,
            },
        )
        aid = employee.id
        a = DifyApp(tenant=user.tenant_id, agent_id=aid)
    a.name, a.mode, a.endpoint = body.name, body.mode, server.endpoint
    if body.api_key:
        a.encrypted = encrypt_secret(body.api_key)
    employee.status = "active" if body.enabled else "inactive"
    employee.metadata_json = {**employee.metadata_json, "dify_mode": body.mode}
    if old and old.agent_id == aid:
        old.encrypted, old.endpoint = a.encrypted, a.endpoint
        db.add(old)
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    if body.revision:
        changed = db.execute(
            update(Policy).where(Policy.agent_id == aid, Policy.tenant == user.tenant_id,
                                 Policy.revision == body.revision).values(revision=body.revision + 1)
        )
        if changed.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "应用已变更，请刷新")
    policy = Policy(
            tenant=user.tenant_id,
            agent_id=aid,
            server=server.id,
            revision=body.revision + 1,
            audience=body.audience,
            operation=body.operation,
            scopes=body.scopes,
        )
    try:
        if body.revision:
            db.merge(policy)
        else:
            db.add(policy)
        db.add_all([a, employee])
        audit(db, user, aid, "configure:" + str(body.revision + 1))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "应用已变更，请刷新") from None
    return {"agent_id": aid}


def resolve(db, user, aid, *, charge=False):
    from app.bluejay import DifyBinding, _legacy_problem, _validate_dify_endpoint

    legacy = db.get(DifyBinding, user.tenant_id)
    if not aid:
        if not legacy:
            raise HTTPException(409, "请选择应用")
        aid = legacy.agent_id
    a, employee, p = owned(db, user, aid)
    if not accounts.allowed_agent(db, user.tenant_id, user.id, aid) or (
        p and not allowed(user, p.audience)
    ):
        raise HTTPException(403, "无应用权限")
    if legacy and legacy.agent_id == aid and _legacy_problem(db, legacy, employee, a):
        raise HTTPException(409, "旧绑定与应用不一致，请管理员核对")
    if charge:
        accounts.check(db, user, aid)
    _validate_dify_endpoint(a.endpoint)
    scope = []
    if p and p.operation:
        profile(user.tenant_id, p.operation)
        scope = p.scopes.get("user:" + user.username) or (
            p.scopes.get("dept:" + user.department) if user.department else None
        )
        if not scope:
            raise HTTPException(403, "未分配数据范围")
    identity = hashlib.sha256(json.dumps([user.tenant_id, user.id, aid]).encode()).hexdigest()
    key = decrypt_secret(a.encrypted)
    fingerprint = hashlib.sha256(
        json.dumps(
            [
                identity,
                user.department,
                user.username,
                a.endpoint,
                key,
                a.mode,
                p.revision if p else 0,
                scope,
            ]
        ).encode()
    ).hexdigest()
    return a, key, identity, fingerprint, p, scope


@router.get("/apps")
def apps(user: User = actor, db: Session = session):
    from app.bluejay import DifyApp

    rows = []
    for app in db.exec(select(DifyApp).where(DifyApp.tenant == user.tenant_id)):
        try:
            *_, p, _scope = resolve(db, user, app.agent_id)
        except (ValueError, HTTPException):
            continue
        server = db.get(Server, p.server) if p else None
        rows.append(
            dict(
                id=app.agent_id,
                name=app.name,
                mode=app.mode,
                server=server.name if server and server.tenant == user.tenant_id else "原有服务",
            )
        )
    return rows


@router.get("/apps/{aid}/form")
def form(aid: str, user: User = actor, db: Session = session):
    a, key, *_ = resolve(db, user, aid)
    return parameters(a.endpoint, key)


def failure_message(exc):
    """Never forward upstream response bodies, request headers or internal URLs."""
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    if isinstance(exc, httpx.HTTPStatusError):
        messages = {
            400: "请检查表单输入，确认已填写必填项。",
            401: "应用服务鉴权失败，请联系管理员。",
            403: "应用服务拒绝访问，请联系管理员核对授权。",
            404: "远端会话或应用不存在，请核对应用后新建会话。",
            429: "应用服务已限流，请稍后核对运行记录。",
        }
        if exc.response.status_code in messages:
            return messages[exc.response.status_code]
    return "应用响应未确认，请核对运行记录，避免重复提交。"


def dify_proxy():
    proxy = os.getenv("BLUEJAY_DIFY_PROXY", "").strip()
    if proxy:
        try:
            parsed = httpx.URL(proxy)
            if parsed.scheme in ("http", "https") and parsed.host:
                return proxy
        except httpx.InvalidURL:
            pass
        raise HTTPException(503, "Dify 代理配置无效")
    return None


def parameters(endpoint, key):
    try:
        response = httpx.get(
            endpoint + "/parameters", proxy=dify_proxy(),
            headers={"Authorization": "Bearer " + key},
            timeout=12,
            trust_env=False, verify=internal_verify(),
        )
        if response.status_code in (401, 403):
            raise HTTPException(502, "应用服务鉴权失败，请联系管理员")
        response.raise_for_status()
        fields = []
        seen = set()
        for item in response.json()["user_input_form"]:
            kind, spec = next(iter(item.items()))
            name = spec["variable"]
            if (not isinstance(name, str) or not name or name in seen or len(seen) >= 100
                    or name in ("__proto__", "constructor", "prototype")):
                raise ValueError
            seen.add(name)
            if name in ("bluejay_delegate", "query", "file"):
                continue
            if kind not in ("text-input", "paragraph", "number", "select"):
                if spec.get("required"):
                    raise HTTPException(422, "尚不支持此应用的必填控件")
                continue
            if kind == "select" and (not isinstance(spec.get("options"), list)
                    or not all(isinstance(o, str) for o in spec["options"])):
                raise ValueError
            if spec.get("max_length") is not None and type(spec["max_length"]) is not int:
                raise ValueError
            fields.append(
                dict(
                    type=kind,
                    variable=name,
                    label=spec.get("label") or name,
                    required=bool(spec.get("required")),
                    options=spec.get("options") or [],
                    default=spec.get("default"),
                    hint=spec.get("hint") or "",
                    max_length=spec.get("max_length"),
                )
            )
        return fields
    except (httpx.HTTPError, ValueError, KeyError, TypeError, StopIteration, AttributeError):
        raise HTTPException(502, "无法获取应用表单，请检查服务与密钥") from None


def validate_inputs(fields, values):
    if values.keys() - {f["variable"] for f in fields}:
        raise HTTPException(422, "表单包含未登记的参数")
    for field in fields:
        name = field["variable"]
        value = values.get(name)
        if value is None or isinstance(value, str) and not value.strip():
            if field.get("required"):
                raise HTTPException(422, "请填写必填项")
            continue
        if field["type"] == "number":
            valid = type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value)
        elif field["type"] == "select":
            valid = isinstance(value, str) and value in field["options"]
        else:
            valid = isinstance(value, str) and len(value) <= min(field.get("max_length") or 100000, 100000)
        if not valid:
            raise HTTPException(422, "请检查表单类型、长度及选项")


def delegate(user, aid, fingerprint, operation):
    return encrypt_secret(
        json.dumps(
            [
                user.tenant_id,
                user.id,
                aid,
                fingerprint,
                operation,
                int(time.time()) + 120,
                uuid4().hex,
            ]
        )
    )


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str
    resource: str = ""


@router.post("/query")
def query(body: Query, authorization: str = Header(default=""), db: Session = session):
    from app.bluejay_catalog import CatalogAudit

    try:
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            raise ValueError
        tenant, uid, aid, bound, op, expires, nonce = json.loads(decrypt_secret(authorization[7:]))
    except (ValueError, TypeError):
        db.add(
            CatalogAudit(
                tenant="unverified",
                actor_id="unknown",
                resource="query",
                event="invalid-delegation",
            )
        )
        db.commit()
        raise HTTPException(403, "受限委托无效") from None
    try:
        user = db.get(User, uid)
        if not user or user.tenant_id != tenant or op != body.operation or time.time() >= expires:
            raise HTTPException(403, "身份、操作或委托期限无效")
        _, _, _, current, p, scope = resolve(db, user, aid)
        if (
            not p
            or not p.operation
            or p.operation != op
            or not secrets.compare_digest(current, bound)
        ):
            raise HTTPException(403, "授权范围已变化")
        if body.resource and body.resource not in scope:
            raise HTTPException(403, "超出数据范围")
        selected = [body.resource] if body.resource else scope
        config = profile(tenant, op)
        credential = os.getenv(config["credential_env"])
        if not credential:
            raise HTTPException(403, "未配置服务身份")
        response = httpx.post(
            safe_url(config["endpoint"]),
            headers={"Authorization": "Bearer " + credential},
            json={"resources": selected, "operation": op},
            trust_env=False, verify=internal_verify(),
            timeout=15,
        )
        response.raise_for_status()
        rows = response.json()["rows"]
        if not isinstance(rows, list) or any(
            not isinstance(r, dict) or r.get("resource") not in selected for r in rows
        ):
            raise HTTPException(403, "业务数据不在授权范围内")
        db.expire_all()
        if resolve(db, db.get(User, uid), aid)[3] != bound:
            raise HTTPException(403, "授权范围已变化")
    except (HTTPException, ValueError, KeyError, TypeError, AttributeError, httpx.HTTPError) as exc:
        reason = exc.detail if isinstance(exc, HTTPException) else "业务查询未确认"
        db.rollback()
        db.add(
            CatalogAudit(tenant=tenant, actor_id=uid, resource=aid, event="query-denied:" + reason)
        )
        db.commit()
        raise HTTPException(403, reason) from None
    audit(db, user, aid, "query:" + op + ":" + nonce)
    db.commit()
    return {"rows": rows}


class Conversation(SQLModel, table=True):
    __tablename__ = "bluejay_dify_session"
    session_id: str = Col(primary_key=True)
    owner: str
    tenant: str
    agent_id: str
    scope: str
    ticket: str = ""
    busy: str = ""


class Turn(SQLModel, table=True):
    __tablename__ = "bluejay_dify_turn"
    tenant: str = Col(primary_key=True)
    owner: str = Col(primary_key=True)
    request_id: str = Col(primary_key=True)
    session_id: str
    status: str = "running"


def can_read(db, user, chat):
    from app.bluejay import DifyApp

    if not chat.agent_id:
        return True
    if not db.get(DifyApp, chat.agent_id):
        return not db.get(Conversation, chat.id)
    if user is None or chat.user_id != user.id or chat.tenant_id != user.tenant_id:
        return False
    try:
        _, _, _, scope, p, _ = resolve(db, user, chat.agent_id)
    except (ValueError, HTTPException):
        return False
    state = db.get(Conversation, chat.id)
    if not state:
        from app.db.models import Message

        return (
            not (p and p.operation)
            or not db.exec(select(Message.id).where(Message.session_id == chat.id)).first()
        )
    return (state.tenant, state.owner, state.agent_id, state.scope) == (
        user.tenant_id,
        user.id,
        chat.agent_id,
        scope,
    )


def handle(loop, request):
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError
    from app.bluejay import DifyInput, dify
    from app.db.models import Message, utc_now
    from app.session.helpers import public_session
    from app.session.session_schema import ChatTurnResponse

    db = loop.db
    uid, tenant, aid = request.user_id, request.tenant_id, request.agent_id
    user = db.get(User, uid)
    if not user or user.tenant_id != tenant:
        raise HTTPException(403, "账号不可用")
    if (
        request.channel != "web"
        or request.interaction_mode != "normal"
        or request.attachments
        or request.use_computer
    ):
        raise HTTPException(422, "应用只接受个人对话，文件请使用应用上传入口")
    _, _, _, scope, _, _ = resolve(db, user, aid, charge=True)
    chat = loop._get_or_create_session(request)
    if (
        (chat.tenant_id, chat.user_id, chat.agent_id) != (tenant, uid, aid)
        or chat.team_id
        or not can_read(db, user, chat)
    ):
        raise HTTPException(403, "会话不属于当前账号或授权范围")
    sid = chat.id
    key = request.client_turn_id or uuid4().hex
    prior = db.get(Turn, (tenant, uid, key))
    if prior:
        raise HTTPException(409, "该请求已受理，请先核对原会话")
    turn = Turn(tenant=tenant, owner=uid, session_id=sid, request_id=key)
    state = db.get(Conversation, sid)
    if not state:
        state = Conversation(tenant=tenant, owner=uid, session_id=sid, agent_id=aid, scope=scope)
        db.add(state)
    ticket = state.ticket
    body = DifyInput(
        agent_id=aid, query=request.message, conversation=ticket, inputs=request.dify_inputs
    )
    try:
        db.add(turn)
        db.flush()
        if (
            db.execute(
                update(Conversation)
                .where(Conversation.session_id == sid, Conversation.busy == "")
                .values(busy=key)
            ).rowcount
            != 1
        ):
            raise HTTPException(409, "当前应用会话仍在运行")
        chat.title = chat.title or request.message[:40]
        db.add(chat)
        db.add(
            Message(
                tenant_id=tenant,
                session_id=sid,
                role="user",
                content=request.message,
                metadata_json={"client_turn_id": key},
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "重复提交，请先核对原会话") from exc
    extra = {}
    try:
        text = "".join(dify(tenant, uid, body, extra))
        db.expire_all()
        if not can_read(db, db.get(User, uid), chat):
            raise HTTPException(403, "授权已发生变化")
        if extra.get("notice"):
            text = extra["notice"] + "\n\n" + text
        if extra.get("files"):
            text += "\n\n" + "\n".join(
                "[下载附件 " + str(i + 1) + "](/bluejay-file/" + aid + "/" + t + ")"
                for i, t in enumerate(extra["files"])
            )
        state.ticket = extra.get("conversation", ticket)
        turn.status = "completed"
        chat.updated_at = utc_now()
        db.add_all(
            [
                chat,
                state,
                turn,
                Message(tenant_id=tenant, session_id=sid, role="assistant", content=text),
            ]
        )
        db.commit()
        return ChatTurnResponse(reply=text, session_id=sid, session_state=public_session(chat))
    except (ValueError, HTTPException, httpx.HTTPError, TypeError) as exc:
        db.rollback()
        turn.status = "unknown"
        db.add(turn)
        db.commit()
        reason = failure_message(exc)
        return ChatTurnResponse(
            reply=reason,
            session_id=sid,
            session_state=public_session(chat),
            runtime_error_code="DIFY_FAILED",
        )
    finally:
        db.rollback()
        db.execute(
            update(Conversation)
            .where(Conversation.session_id == sid, Conversation.busy == key)
            .values(busy="")
        )
        db.commit()
