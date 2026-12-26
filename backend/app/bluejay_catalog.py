"""RC6 managed applications. Only deployment-owned service profiles can be contacted."""

import base64
import hashlib
import json
import os
import re
import time
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from app.bluejay_trust import verify as internal_verify
import yaml
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from jsonschema import Draft202012Validator, SchemaError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, Column, UniqueConstraint, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field as Col
from sqlmodel import Session, SQLModel, select

from app.db.database import get_session
from app.db.models import AgentProfile, User
from app.security.auth import get_current_user
from app.security.encryption import decrypt_secret, encrypt_secret
from app.tools.mcp_client import MCPClientError, discover_mcp_server, execute_mcp_tool

router = APIRouter(prefix="/api/bluejay/catalog")
actor = Depends(get_current_user)
session = Depends(get_session)


def uid():
    return uuid4().hex


class CatalogGrant(SQLModel, table=True):
    tenant: str = Col(primary_key=True)
    subject: str = Col(primary_key=True)
    allow: bool


class CatalogApp(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint("tenant", "owner", "request_id"),
        UniqueConstraint("tenant", "space", "remote"),
    )
    id: str = Col(default_factory=uid, primary_key=True)
    tenant: str = Col(index=True)
    owner: str
    request_id: str
    digest: str
    name: str
    space: str
    remote: str | None = None
    state: str = "pending"
    source: str = ""
    policy: dict = Col(sa_column=Column(JSON))
    params: dict = Col(sa_column=Column(JSON))
    tool: str = ""
    revision: int = 1
    employee: str = ""
    checked: int = 0
    issue: str = ""
    lease: float = 0


class CatalogRun(SQLModel, table=True):
    id: str = Col(default_factory=uid, primary_key=True)
    tenant: str = Col(index=True)
    owner: str
    app: str
    version: int
    department: str
    started: float = Col(default_factory=time.time)
    elapsed: int = 0
    status: str = "running"
    reason: str = ""
    retry_of: str = ""
    result: str = ""


class CatalogAudit(SQLModel, table=True):
    id: str = Col(default_factory=uid, primary_key=True)
    tenant: str = Col(index=True)
    actor_id: str
    resource: str
    event: str
    at: float = Col(default_factory=time.time)


def audit(db, user, key, event):
    db.add(CatalogAudit(tenant=user.tenant_id, actor_id=user.id, resource=key, event=event))


def deny(db, user, key, reason):
    db.rollback()
    audit(db, user, key, reason)
    db.commit()
    raise HTTPException(403, reason)


def admin(user=actor):
    if user.role != "admin":
        raise HTTPException(403, "需要企业管理员权限")
    return user


administrator = Depends(admin)


def developer(db, u):
    if u.role == "admin":
        return True
    for who in ["user:" + u.username, "dept:" + u.department if u.department else None]:
        if who and (g := db.get(CatalogGrant, (u.tenant_id, who))):
            return g.allow
    return False


def allowed(u, subjects):
    return (
        "*" in subjects
        or "user:" + u.username in subjects
        or bool(u.department and "dept:" + u.department in subjects)
    )


def visible(a, u, db):
    from app.bluejay_accounts import allowed_agent
    if a.employee and not allowed_agent(db, u.tenant_id, u.id, a.employee):
        return False
    if a.tenant != u.tenant_id:
        return False
    return allowed(u, a.policy["audience"]) if a.policy["public"] else a.owner == u.id


def profiles(u):
    raw = json.loads(os.getenv("BLUEJAY_MANAGED_SERVICES", "{}"))
    return {k: v for k, v in raw.items() if v.get("tenant") == u.tenant_id}


def profile(u, key):
    p = profiles(u).get(key)
    if not p:
        raise HTTPException(409, "尚未配置此内网服务")
    return p


def safe_url(url):
    target = urlsplit(url)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username
        or target.fragment
        or target.query
    ):
        raise HTTPException(409, "需要运维预设的内网 HTTPS 地址")
    return url


def bridge(p, action, u, **body):
    """Enterprise adapter contract, never a Dify console session or a client-supplied URL."""
    secret = os.getenv(p.get("credential_env", ""))
    if not secret or not p.get("broker"):
        raise HTTPException(409, "缺少企业接管或委托服务")
    try:
        r = httpx.post(
            safe_url(p["broker"]).rstrip("/") + "/" + action,
            headers={"Authorization": "Bearer " + secret},
            json={"tenant": u.tenant_id, "actor": u.id, "space": p["workspace"], **body},
            timeout=25,
            trust_env=False, verify=internal_verify(),
            follow_redirects=False,
        )
        r.raise_for_status()
        result = r.json()
        if isinstance(result, dict):
            return result
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    raise HTTPException(503, "内网服务未确认，请核对连接和授权")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Grant(Strict):
    subject: str = Field(pattern=r"^(user|dept):[^\s:]{1,100}$")
    allow: bool | None


@router.put("/grants")
def grant(body: Grant, u=administrator, db: Session = session):
    old = db.get(CatalogGrant, (u.tenant_id, body.subject))
    if body.allow is None:
        if old:
            db.delete(old)
    else:
        row = old or CatalogGrant(tenant=u.tenant_id, subject=body.subject)
        row.allow = body.allow
        db.add(row)
    audit(db, u, body.subject, "developer:" + str(body.allow))
    db.commit()
    return {"saved": True}


def parse_dsl(text):
    def invalid():
        raise HTTPException(422, "请上传有效的 Dify YAML，移除凭据、外部地址和可执行节点")

    if len(text.encode()) > 524288:
        invalid()
    try:
        depth = 0
        for e in yaml.parse(text, Loader=yaml.SafeLoader):
            if getattr(e, "anchor", None) or getattr(e, "tag", None):
                invalid()
            if isinstance(e, yaml.events.CollectionStartEvent):
                depth += 1
            if isinstance(e, yaml.events.CollectionEndEvent):
                depth -= 1
            if depth > 36:
                invalid()
        data = yaml.safe_load(text)
        if data["kind"] != "app" or data["app"]["mode"] not in {
            "workflow",
            "advanced-chat",
            "chat",
            "agent-chat",
            "completion",
        }:
            invalid()
        name = data["app"]["name"].strip()
        if not name or len(name) > 100 or "\n" in name:
            invalid()

        def inspect(node):
            if isinstance(node, list):
                for item in node:
                    inspect(item)
            elif isinstance(node, dict):
                for k, v in node.items():
                    if not isinstance(k, str) or (
                        v
                        and re.search(
                            r"(?i)^(api[_-]?key|password|secret|authorization|access_token)$", k
                        )
                    ):
                        invalid()
                    if k == "type" and v in ("code", "http-request"):
                        invalid()
                    inspect(v)
            elif isinstance(node, str) and re.search(
                r"(?i)https?://|bearer\s+\S+|sk-[\w-]{12,}", node
            ):
                invalid()

        inspect(data)
        nodes = data.get("workflow", {}).get("graph", {}).get("nodes", [])
        fields = []
        for node in nodes:
            if node["data"]["type"] == "start":
                fields += node["data"].get("variables", [])
        if data["app"]["mode"] in ("workflow", "advanced-chat") and not any(
            n["data"]["type"] == "start" for n in nodes
        ):
            invalid()
        result = {"type": "object", "properties": {}, "required": []}
        for field in fields:
            key = field["variable"]
            if not re.fullmatch(r"[a-zA-Z][\w]{0,99}", key):
                invalid()
            spec = {
                "title": field.get("label") or key,
                "type": "number" if field.get("type") == "number" else "string",
            }
            if field.get("options"):
                spec["enum"] = field["options"]
            result["properties"][key] = spec
            if field.get("required"):
                result["required"].append(key)
        json.dumps(result, allow_nan=False)
        return name, result
    except (ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError, RecursionError):
        invalid()


class Policy(Strict):
    employee: bool = True
    skill: bool = False
    agents: list[str] = Field(default_factory=list, max_length=100)
    public: bool = False
    audience: list[str] = Field(default_factory=list, max_length=500)
    auto: bool = False
    confirm: bool = True
    enabled: bool = True


class Import(Strict):
    space: str = Field(min_length=1, max_length=100)
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    dsl: str = Field(default="", max_length=524288)
    tool: str = Field(default="", max_length=150)
    policy: Policy


def check_policy(db, u, policy):
    if not policy.employee and not policy.skill:
        raise HTTPException(422, "至少启用一种形态")
    if policy.public and u.role != "admin":
        deny(db, u, "public", "无公共发布权限")
    if policy.public and not policy.audience:
        raise HTTPException(422, "请指定使用范围")
    for key in policy.agents:
        agent = db.get(AgentProfile, key)
        if not agent or agent.tenant_id != u.tenant_id:
            raise HTTPException(422, "员工不存在")


def asset(db, u, key, manage=False):
    a = db.get(CatalogApp, key)
    if not a or a.tenant != u.tenant_id:
        raise HTTPException(404, "应用不存在")
    if manage:
        if u.role != "admin" and (a.owner != u.id or a.policy["public"] or not developer(db, u)):
            deny(db, u, key, "无维护权限")
    elif not visible(a, u, db) or a.state != "ready" or not a.policy["enabled"]:
        deny(db, u, key, "无调用权限或应用未就绪")
    return a


def view(a):
    return {
        "id": a.id,
        "name": a.name,
        "state": a.state,
        "params": a.params,
        "policy": a.policy,
        "version": a.revision,
        "employee": a.employee,
        "space": a.space,
        "checked": a.checked,
        "issue": a.issue,
    }


@router.get("")
def catalog(u: User = actor, db: Session = session):
    dev = developer(db, u)
    rows = db.exec(select(CatalogApp).where(CatalogApp.tenant == u.tenant_id)).all()
    return {
        "developer": dev,
        "spaces": [
            k
            for k, v in profiles(u).items()
            if dev and (u.role == "admin" or allowed(u, v.get("developers", [])))
        ],
        "apps": [
            {
                **view(a),
                "policy": {
                    k: v
                    for k, v in a.policy.items()
                    if k in ("employee", "skill", "auto", "confirm")
                },
            }
            for a in rows
            if visible(a, u, db) and a.state == "ready" and a.policy["enabled"]
        ],
        "owned": [view(a) for a in rows if a.owner == u.id and not a.policy["public"] and dev],
    }


@router.post("/imports")
def create(body: Import, u: User = actor, db: Session = session):
    p = profile(u, body.space)
    if not developer(db, u) or (u.role != "admin" and not allowed(u, p.get("developers", []))):
        deny(db, u, body.space, "无空间导入权限")
    check_policy(db, u, body.policy)
    if bool(body.dsl) == bool(body.tool):
        raise HTTPException(422, "请选择一种来源")
    if body.tool:
        admin(u)
        name, params = body.tool, {}
    else:
        name, params = parse_dsl(body.dsl)
    digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    existing = db.exec(
        select(CatalogApp).where(
            CatalogApp.tenant == u.tenant_id,
            CatalogApp.owner == u.id,
            CatalogApp.request_id == body.request_id,
        )
    ).first()
    if existing:
        if existing.digest != digest:
            raise HTTPException(409, "请求标识已用于其他内容")
        return view(existing)
    if p.get("independent", False) and bridge(p, "verify", u).get("takeover") is not True:
        deny(db, u, body.space, "企业管理员无法接管该空间")
    a = CatalogApp(
        tenant=u.tenant_id,
        owner=u.id,
        request_id=body.request_id,
        digest=digest,
        name=name,
        space=body.space,
        policy=body.policy.model_dump(),
        source=encrypt_secret(body.dsl) if body.dsl else "",
        params=params,
        tool=body.tool,
    )
    db.add(a)
    audit(db, u, a.id, "import")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        other = db.exec(
            select(CatalogApp).where(
                CatalogApp.tenant == u.tenant_id,
                CatalogApp.owner == u.id,
                CatalogApp.request_id == body.request_id,
            )
        ).first()
        if other and other.digest == digest:
            return view(other)
        raise HTTPException(409, "请求标识冲突")
    return activate(a, u, db, "")


def connection(p, token):
    mode = p.get("transport", "streamable_http")
    if mode not in ("streamable_http", "sse") or not token:
        raise HTTPException(403, "缺少受限凭据")
    return {
        "_managed": True,
        "transport": mode,
        "url": safe_url(p["url"]),
        "headers": {"Authorization": "Bearer " + token},
    }


def discover(p, u):
    token = bridge(p, "delegate", u, scope="tools/list").get("token")
    config = connection(p, token)
    try:
        return discover_mcp_server(config)["tools"]
    except (MCPClientError, httpx.HTTPError, ValueError, OSError):
        raise HTTPException(503, "MCP 发现失败")


def sync_employee(a, db):
    if a.policy["employee"] and not a.employee:
        employee = AgentProfile(
            tenant_id=a.tenant,
            name=a.name + " · " + a.id[:8],
            description="受管应用",
            metadata_json={
                "runtime": "dify",
                "hidden_from_staffdeck": True,
                "catalog_id": a.id,
                "owner_user_id": a.owner,
            },
        )
        db.add(employee)
        a.employee = employee.id


def activate(a, u, db, manual):
    p = profile(u, a.space)
    if a.state == "ready":
        return view(a)
    now = time.time()
    lock = db.execute(
        update(CatalogApp)
        .where(CatalogApp.id == a.id, CatalogApp.state != "ready", CatalogApp.lease < now)
        .values(lease=now + 180)
    )
    if lock.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "已有导入任务正在处理")
    db.commit()
    db.refresh(a)
    try:
        if a.source:
            receipt = bridge(
                p,
                "provision",
                u,
                key=a.id,
                owner=a.owner,
                remote=manual or a.remote,
                dsl=decrypt_secret(a.source) if not (manual or a.remote) else "",
            )
            if receipt.get("takeover") is not True or receipt.get("isolated") is not True:
                raise HTTPException(403, "未验证企业接管和资源隔离")
            remote = receipt.get("remote")
            if not isinstance(remote, str) or not remote or (a.remote and remote != a.remote):
                raise HTTPException(409, "缺少远端应用标识")
            a.remote = remote
            if receipt.get("published") is not True:
                raise HTTPException(409, "需管理员补齐依赖或发布")
            a.tool = receipt.get("tool", "")
        else:
            a.remote = "mcp:" + a.tool
        spec = next((t for t in discover(p, u) if t["name"] == a.tool), None)
        if not spec or not a.tool:
            raise HTTPException(409, "工具未发布")
        validate_schema(spec["input_schema"])
        a.params = spec["input_schema"]
        if a.tool not in p.get("readonly_tools", []):
            raise HTTPException(403, "未验证只读风险")
        a.state = "ready"
        a.source = ""
        a.issue = ""
        a.checked = int(time.time())
        sync_employee(a, db)
    except HTTPException as exc:
        a.state = "blocked" if exc.status_code == 403 else "pending"
        a.issue = str(exc.detail)
        audit(db, u, a.id, str(exc.detail))
    db.add(a)
    a.lease = 0
    audit(db, u, a.id, a.state)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        a.lease = 0
        a.state = "blocked"
        a.issue = "远端应用已绑定，请检查空间和应用标识"
        db.add(a)
        audit(db, u, a.id, a.issue)
        db.commit()
    return view(a)


class Resume(Strict):
    remote: str = Field(default="", max_length=160)


@router.post("/imports/{key}/resume")
def resume(key: str, body: Resume, u=administrator, db: Session = session):
    a = asset(db, u, key, True)
    return activate(a, u, db, body.remote)


@router.put("/apps/{key}")
def change(key: str, body: Policy, u: User = actor, db: Session = session):
    a = asset(db, u, key, True)
    check_policy(db, u, body)
    if a.lease > time.time():
        raise HTTPException(409, "正在导入，请稍后重试")
    if a.policy["public"] != body.public:
        raise HTTPException(409, "不可改变应用归属")
    a.policy = body.model_dump()
    if a.state == "ready":
        sync_employee(a, db)
    a.revision += 1
    db.add(a)
    audit(db, u, key, "policy")
    db.commit()
    return view(a)


def validate_schema(schema):
    if (
        not isinstance(schema, dict)
        or schema.get("type") != "object"
        or len(json.dumps(schema)) > 65536
        or not isinstance(schema.get("properties", {}), dict)
        or any(not isinstance(prop, dict) for prop in schema.get("properties", {}).values())
        or any(k in json.dumps(schema) for k in ('"$ref"', '"$dynamicRef"', '"$recursiveRef"'))
    ):
        raise HTTPException(409, "暂不支持此工具参数定义")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise HTTPException(409, "工具参数定义无效")


class Invocation(Strict):
    inputs: dict = Field(default_factory=dict)
    confirmed: bool = False
    retry_of: str = ""
    attachments: dict[str, str] = Field(default_factory=dict, max_length=5)


@router.post("/apps/{key}/files")
def upload(key: str, file: UploadFile, u: User = actor, db: Session = session):
    a = asset(db, u, key)
    name = file.filename or ""
    if not re.fullmatch(
        r"[\w .()-]{1,120}\.(?:xlsx|pdf|csv|txt|md|docx|png|jpe?g)", name, re.IGNORECASE
    ):
        raise HTTPException(422, "不支持此附件")
    data = file.file.read(10485761)
    if not data or len(data) > 10485760:
        raise HTTPException(422, "附件为空或超过 10 MB")
    p = profile(u, a.space)
    response = bridge(
        p, "upload", u, app=a.remote, filename=name, content=base64.b64encode(data).decode()
    )
    if not response.get("file"):
        raise HTTPException(409, "未获得文件引用")
    ticket = encrypt_secret(
        json.dumps([u.tenant_id, u.id, a.id, a.revision, time.time() + 3600, response["file"]])
    )
    audit(db, u, key, "upload")
    db.commit()
    return {"ticket": ticket}


def summary(run):
    return {
        "id": run.id,
        "app": run.app,
        "status": run.status,
        "elapsed": run.elapsed,
        "reason": run.reason,
        "answer": decrypt_secret(run.result) if run.result and run.status == "success" else "",
    }


def execute(db, u, a, body, agent=None):
    from app.bluejay_accounts import check
    check(db, u, a.employee)
    if agent is not None and (
        not a.policy["auto"]
        or not a.policy["skill"]
        or (a.policy["agents"] and agent not in a.policy["agents"])
        or a.policy["confirm"]
    ):
        deny(db, u, a.id, "不允许自动执行，请打开应用确认")
    if a.policy["confirm"] and not body.confirmed:
        raise HTTPException(409, "请确认参数")
    if body.retry_of:
        old = db.get(CatalogRun, body.retry_of)
        if (
            not old
            or (old.tenant, old.owner, old.app) != (u.tenant_id, u.id, a.id)
            or old.status not in ("failed", "cancelled")
        ):
            raise HTTPException(409, "原运行状态不允许重试")
    validate_schema(a.params)
    for field, ticket in body.attachments.items():
        try:
            tenant, owner, app, version, expiry, value = json.loads(decrypt_secret(ticket))
        except (TypeError, ValueError):
            deny(db, u, a.id, "附件凭据无效")
        if (tenant, owner, app, version) != (
            u.tenant_id,
            u.id,
            a.id,
            a.revision,
        ) or expiry < time.time():
            deny(db, u, a.id, "附件已过期或不属于此会话")
        body.inputs[field] = value
    for field, spec in a.params.get("properties", {}).items():
        if (
            (field == "file" or spec.get("format") in ("file", "binary"))
            and field in body.inputs
            and field not in body.attachments
        ):
            deny(db, u, a.id, "请使用上传代理提供附件")
    if len(json.dumps(body.inputs)) > 1000000 or not Draft202012Validator(a.params).is_valid(
        body.inputs
    ):
        raise HTTPException(422, "参数缺失或类型不符合要求")
    p = profile(u, a.space)
    if a.tool not in p.get("readonly_tools", []):
        deny(db, u, a.id, "未授权或高风险写入")
    run = CatalogRun(
        tenant=u.tenant_id,
        owner=u.id,
        department=u.department or "",
        app=a.id,
        version=a.revision,
        retry_of=body.retry_of,
    )
    db.add(run)
    audit(db, u, run.id, "invoke")
    db.commit()
    key = run.id
    phase = "failed"
    try:
        spec = next((t for t in discover(p, u) if t["name"] == a.tool), None)
        if not spec or spec["input_schema"] != a.params:
            raise HTTPException(409, "工具定义已变化，请管理员复核")
        auth = bridge(
            p, "delegate", u, scope="tools/call", tool=a.tool, app=a.remote, run=key, owner=a.owner
        )
        if auth.get("risk") != "low" or not auth.get("token"):
            raise HTTPException(403, "风险或身份未获验证")
        db.refresh(a)
        db.refresh(u)
        asset(db, u, a.id)
        if a.revision != run.version:
            raise HTTPException(409, "执行策略已更新")
        db.refresh(run)
        if run.status != "running":
            return summary(run)
        phase = "unknown"
        data = execute_mcp_tool(
            connection(p, auth["token"]), body.inputs, timeout_seconds=180, tool_name=a.tool
        )
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        if len(text.encode()) > 2000000 or re.search(r"(?i)https?://|bearer\s", text):
            raise HTTPException(409, "结果包含未代理链接或超过大小限制")
        status, reason, result = "success", "", encrypt_secret(text)
    except (HTTPException, MCPClientError, httpx.HTTPError, ValueError, TypeError, OSError) as exc:
        status, reason, result = (
            phase,
            str(exc.detail) if isinstance(exc, HTTPException) else "服务未确认结果",
            "",
        )
    elapsed = int((time.time() - run.started) * 1000)
    db.execute(
        update(CatalogRun)
        .where(CatalogRun.id == key, CatalogRun.status == "running")
        .values(status=status, elapsed=elapsed, result=result, reason=reason)
    )
    audit(db, u, key, reason or status)
    db.commit()
    db.refresh(run)
    db.refresh(u)
    own_run(db,u,key)
    return summary(run)


@router.post("/apps/{key}/runs")
def invoke(key: str, body: Invocation, u: User = actor, db: Session = session):
    return execute(db, u, asset(db, u, key), body)


def own_run(db, u, key):
    row = db.get(CatalogRun, key)
    if not row or row.tenant != u.tenant_id or row.owner != u.id:
        raise HTTPException(404, "运行不存在")
    from app.bluejay_adapter import Use
    from app.bluejay_dify import resolve
    app=asset(db,u,row.app)
    if row.department!=(u.department or "") or row.version!=app.revision:
        deny(db,u,key,"原调用的部门或应用版本已变化")
    use=db.get(Use,key)
    if use and (use.tenant!=u.tenant_id or use.owner!=u.id or resolve(db,u,use.agent_id)[3]!=use.scope):
        deny(db,u,key,"原调用的数据范围已变化")
    return row, app


@router.get("/runs")
def runs(u: User = actor, db: Session = session):
    query = (
        select(CatalogRun)
        .where(CatalogRun.tenant == u.tenant_id, CatalogRun.owner == u.id)
        .order_by(CatalogRun.started.desc())
        .limit(20)
    )
    return [
        {"id": r.id, "app": r.app, "status": r.status, "started": r.started} for r in db.exec(query)
    ]


@router.get("/runs/{key}")
def read_run(key: str, u: User = actor, db: Session = session):
    row, a = own_run(db, u, key)
    out = summary(row)
    if row.status in ("running", "unknown"):
        p = profile(u, a.space)
        if p.get("events"):
            info = bridge(p, "progress", u, run=key, app=a.remote)
            out["nodes"] = [
                {"label": str(n.get("label", ""))[:80], "status": str(n.get("status", ""))[:24]}
                for n in info.get("nodes", [])[:100]
            ]
    return out


@router.post("/runs/{key}/stop")
def stop(key: str, u: User = actor, db: Session = session):
    row, a = own_run(db, u, key)
    if row.status not in ("running", "unknown"):
        return summary(row)
    if bridge(profile(u, a.space), "stop", u, run=key, app=a.remote).get("stopped") is not True:
        raise HTTPException(409, "远端未确认停止，任务可能仍在运行")
    db.execute(
        update(CatalogRun)
        .where(CatalogRun.id == key, CatalogRun.status.in_(["running", "unknown"]))
        .values(status="cancelled", elapsed=int((time.time() - row.started) * 1000))
    )
    audit(db, u, key, "stop")
    db.commit()
    db.refresh(row)
    return summary(row)


@router.get("/admin")
def dashboard(u=administrator, db: Session = session):
    stats = {}
    for r in db.exec(
        select(CatalogRun)
        .where(CatalogRun.tenant == u.tenant_id)
        .order_by(CatalogRun.started.desc())
        .limit(1000)
    ):
        group = stats.setdefault(
            (r.app, r.department),
            {
                "app": r.app,
                "department": r.department,
                "total": 0,
                "elapsed": 0,
                "status": {},
                "errors": {},
            },
        )
        group["total"] += 1
        group["elapsed"] += r.elapsed
        group["status"][r.status] = group["status"].get(r.status, 0) + 1
        if r.reason:
            group["errors"][r.reason] = group["errors"].get(r.reason, 0) + 1
    return {
        "stats": list(stats.values()),
        "spaces": list(profiles(u)),
        "apps": [
            view(a) for a in db.exec(select(CatalogApp).where(CatalogApp.tenant == u.tenant_id))
        ],
        "grants": db.exec(select(CatalogGrant).where(CatalogGrant.tenant == u.tenant_id)).all(),
        "audit": db.exec(
            select(CatalogAudit)
            .where(CatalogAudit.tenant == u.tenant_id)
            .order_by(CatalogAudit.at.desc())
            .limit(50)
        ).all(),
    }


class Discovery(Strict):
    space: str = ""
    url: str = ""
    transport: Literal["streamable_http", "sse"] = "streamable_http"


@router.post("/discover")
def inspect_service(body: Discovery, u=administrator):
    key = body.space or next(
        (
            k
            for k, p in profiles(u).items()
            if body.url
            and p["url"] == body.url
            and p.get("transport", "streamable_http") == body.transport
        ),
        "",
    )
    p = profile(u, key)
    if body.url and body.url != p["url"]:
        raise HTTPException(422, "地址与运维预设不匹配")
    return {
        "space": key,
        "checked": int(time.time()),
        "tools": [
            {
                "name": t["name"],
                "params": t["input_schema"],
                "allowed": t["name"] in p.get("readonly_tools", []),
            }
            for t in discover(p, u)
        ],
    }


def dispatch(db, u, agent, arguments):
    key = arguments.get("app_id")
    if not key:
        rows = db.exec(
            select(CatalogApp).where(CatalogApp.tenant == u.tenant_id, CatalogApp.state == "ready")
        )
        return {
            "choices": [
                {"app_id": a.id, "name": a.name, "params": a.params, "confirm": a.policy["confirm"]}
                for a in rows
                if visible(a, u, db)
                and a.policy["auto"]
                and a.policy["enabled"]
                and a.policy["skill"]
                and (not a.policy["agents"] or agent in a.policy["agents"])
            ]
        }
    a = asset(db, u, key)
    inputs = dict(arguments.get("inputs", {}))
    if "query" in a.params.get("properties", {}):
        inputs.setdefault("query", arguments.get("query", ""))
    return execute(db, u, a, Invocation(inputs=inputs), agent)


class DeliveryMount(SQLModel, table=True):
    tenant: str = Col(primary_key=True)
    name: str = ""


class MountChoice(Strict):
    name: str = Field(max_length=80)


def delivery_options(tenant):
    paths = json.loads(os.getenv("BLUEJAY_DELIVERY_MOUNTS", "{}"))
    return {name: obj["root"] for name, obj in paths.items() if obj["tenant"] == tenant}


@router.get("/delivery")
def delivery_settings(u=administrator, db: Session = session):
    selected = db.get(DeliveryMount, u.tenant_id)
    return {
        "name": selected.name if selected else "",
        "mounts": list(delivery_options(u.tenant_id)),
    }


@router.put("/delivery")
def configure_delivery(body: MountChoice, u=administrator, db: Session = session):
    if body.name and body.name not in delivery_options(u.tenant_id):
        deny(db, u, "delivery", "共享盘未获授权")
    row = db.get(DeliveryMount, u.tenant_id) or DeliveryMount(tenant=u.tenant_id)
    row.name = body.name
    db.add(row)
    audit(db, u, "delivery", "mount:" + body.name)
    db.commit()
    return delivery_settings(u, db)


def delivery_path(db, tenant, owner, filename):
    """Opt-in only. A mount belongs to one tenant, the server selects the employee ID."""
    from pathlib import Path

    row = db.get(DeliveryMount, tenant)
    if not row or not row.name:
        return None
    user = db.get(User, owner)
    if (
        not user
        or user.tenant_id != tenant
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", user.username)
    ):
        raise ValueError("Invalid employee number")
    base = delivery_options(tenant).get(row.name)
    if not base:
        raise ValueError("Delivery mount removed")
    if (
        sum(
            item["root"] == base
            for item in json.loads(os.environ["BLUEJAY_DELIVERY_MOUNTS"]).values()
        )
        != 1
    ):
        raise ValueError("Mount must belong to one tenant")
    root = Path(base)
    if not root.is_absolute() or root == root.parent or root.resolve(strict=True) != root:
        raise ValueError("Invalid delivery root")
    directory = root / user.username
    if (
        directory.is_symlink()
        or directory.resolve(strict=True) != directory
        or not directory.is_dir()
    ):
        raise ValueError("No provisioned directory")
    target = directory / filename
    if (
        target.parent != directory
        or target.is_symlink()
        or target.resolve() != target
        or target.exists()
    ):
        raise ValueError("Only new documents are permitted")
    return target
