"""Private, stateless MCP endpoint for explicitly registered read-only Dify tools."""

import json
import os
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlmodel import Field, SQLModel, Session

from app import bluejay_catalog as catalog
from app.bluejay_dify import resolve
from app.db.database import get_session
from app.db.models import User
from app.security.encryption import decrypt_secret, encrypt_secret

router = APIRouter(prefix="/adapter")
session = Depends(get_session)
bearer = Header(default="")


class Use(SQLModel, table=True):
    __tablename__ = "bluejay_mcp_use"
    run: str = Field(primary_key=True)
    tenant: str
    owner: str
    agent_id: str
    scope: str


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant: str
    actor: str
    space: str
    scope: Literal["tools/list", "tools/call"]
    tool: str = ""
    run: str = ""
    app: str = ""
    owner: str = ""


def deny(db, reason, user=None):
    db.rollback()
    db.add(
        catalog.CatalogAudit(
            tenant=user.tenant_id if user else "unverified",
            actor_id=user.id if user else "unknown",
            resource="adapter",
            event=reason,
        )
    )
    db.commit()
    raise HTTPException(403, reason)


def context(db, body):
    user = db.get(User, body.actor)
    if not user or user.tenant_id != body.tenant:
        deny(db, "委托身份无效")
    matches = [
        (name, p)
        for name, p in catalog.profiles(user).items()
        if p.get("workspace") == body.space and p.get("dify_tools")
    ]
    if len(matches) != 1:
        deny(db, "适配空间不存在或重复", user)
    name, p = matches[0]
    tools = {}
    for tool, aid in p["dify_tools"].items():
        if tool not in p.get("readonly_tools", []):
            continue
        try:
            a, _, _, scope, _, _ = resolve(db, user, aid)
        except (ValueError, HTTPException):
            continue
        if aid and a.agent_id == aid:
            tools[tool] = (aid, scope)
    if body.scope == "tools/call":
        run = db.get(catalog.CatalogRun, body.run)
        if not run or (run.tenant, run.owner, run.department, run.status) != (
            body.tenant,
            user.id,
            user.department or "",
            "running",
        ):
            deny(db, "调用不属于当前员工或已结束", user)
        app = catalog.asset(db, user, run.app)
        if (
            body.tool not in tools
            or (app.space, app.tool, app.remote, app.owner, app.revision)
            != (name, body.tool, body.app, body.owner, run.version)
            or app.remote != "mcp:" + body.tool
        ):
            deny(db, "工具未授权或版本已变化", user)
        tools = {body.tool: tools[body.tool]}
    return user, p, tools


@router.post("/delegate")
def grant(body: Grant, authorization: str = bearer, db: Session = session):
    presets = json.loads(os.getenv("BLUEJAY_MANAGED_SERVICES", "{}"))
    keys = [
        os.getenv(p.get("credential_env", ""))
        for p in presets.values()
        if p.get("tenant") == body.tenant
        and p.get("workspace") == body.space
        and p.get("dify_tools")
    ]
    if (
        len(keys) != 1
        or not keys[0]
        or not secrets.compare_digest(authorization.encode(), ("Bearer " + keys[0]).encode())
    ):
        deny(db, "委托服务认证失败")
    user, p, tools = context(db, body)
    token = encrypt_secret(json.dumps(["dify-mcp", body.model_dump(), time.time() + 60, tools]))
    catalog.audit(db, user, body.run or body.space, "delegate:" + body.scope)
    db.commit()
    return {"risk": "low", "token": token}


@router.post("/mcp")
def rpc(body: dict, authorization: str = bearer, db: Session = session):
    from app.bluejay import DifyInput, dify
    from sqlalchemy.exc import IntegrityError

    try:
        if not authorization.startswith("Bearer "):
            raise ValueError
        kind, data, expiry, saved = json.loads(decrypt_secret(authorization[7:]))
        if kind != "dify-mcp" or expiry <= time.time():
            raise ValueError
        bound = Grant(**data)
    except (ValueError, TypeError):
        deny(db, "MCP 委托无效或过期")
    user, p, tools = context(db, bound)
    if json.loads(json.dumps(tools)) != saved:
        deny(db, "MCP 范围已变化", user)
    method = body.get("method")
    params = body.get("params") or {}
    if body.get("jsonrpc") != "2.0" or not isinstance(params, dict):
        deny(db, "协议无效", user)
    if method == "initialize":
        result = {
            "protocolVersion": params.get("protocolVersion", "2025-03-26"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "Bluejay", "version": "1"},
        }
    elif method == "notifications/initialized":
        return Response(status_code=202)
    elif method == bound.scope == "tools/list":
        result = {
            "tools": [
                {
                    "name": name,
                    "description": "受限只读查询",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "minLength": 1, "maxLength": 32000}
                        },
                        "required": ["query"],
                        "additionalProperties": False,
                    },
                }
                for name in tools
            ]
        }
    elif method == bound.scope == "tools/call" and params.get("name") == bound.tool:
        args = params.get("arguments")
        if not isinstance(args, dict) or set(args) != {"query"}:
            deny(db, "调用参数无效", user)
        aid, scope = tools[bound.tool]
        req = DifyInput(agent_id=aid, query=args["query"])
        db.add(Use(run=bound.run, tenant=user.tenant_id, owner=user.id, agent_id=aid, scope=scope))
        try:
            db.commit()
        except IntegrityError:
            deny(db, "重复调用", user)
        answer = "".join(dify(bound.tenant, bound.actor, req))
        result = {"content": [{"type": "text", "text": answer}]}
    else:
        deny(db, "操作不属于当前委托", user)
    return {"jsonrpc": "2.0", "id": body.get("id"), "result": result}
