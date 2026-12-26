"""RC7 per-account policy and monthly metering. All timestamps are UTC."""

from datetime import datetime, timedelta
from time import time
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field as Column
from sqlmodel import Session, SQLModel, select

from app.db.database import engine, get_session
from app.db.models import AgentEvent, AgentProfile, ChatSession, User, utc_now
from app.security.auth import get_current_user
from app.security.permissions import ensure_tenant_admin

router = APIRouter(prefix="/accounts/{user_id}")


def record_change(db, user, uid, event):
    from app.bluejay_catalog import audit

    audit(db, user, uid, event)


class UserQuota(SQLModel, table=True):
    tenant_id: str = Column(primary_key=True)
    user_id: str = Column(primary_key=True)
    monthly_token_limit: int = Column(default=0, sa_type=BigInteger)
    updated_at: float = Column(default_factory=time)


class TokenCall(SQLModel, table=True):
    id: str = Column(primary_key=True, default_factory=lambda: uuid4().hex)
    tenant: str = Column(index=True)
    owner: str = Column(index=True)
    source: str
    started: datetime = Column(default_factory=utc_now)
    state: str = "running"
    tokens: int | None = Column(default=None, sa_type=BigInteger)
    slot: str | None = Column(default=None, unique=True)


class UsageCorrection(SQLModel, table=True):
    reference: str = Column(primary_key=True)
    actor: str
    tenant: str
    owner: str
    tokens: int = Column(sa_type=BigInteger)
    created: datetime = Column(default_factory=utc_now)


def hidden(agent, uid):
    ids = (agent.metadata_json or {}).get("hidden_user_ids", [])
    return not isinstance(ids, list) or uid in ids


def allowed_agent(db, tenant, uid, aid):
    row = db.get(AgentProfile, aid)
    return bool(row and row.tenant_id == tenant and row.status == "active" and not hidden(row, uid))


def count_tokens(data):
    if not isinstance(data, dict):
        return None
    total = data.get("total_tokens")
    if total is None:
        a = data.get("input_tokens", data.get("prompt_tokens"))
        b = data.get("output_tokens", data.get("completion_tokens"))
        if all(type(i) is int and i >= 0 for i in (a, b)):
            total = a + b
    return total if type(total) is int and 0 <= total < 2**63 else None


def usage(db, tenant, uid, now=None):
    start = (now or utc_now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + (start.month == 12), month=start.month % 12 + 1)
    quota = db.get(UserQuota, (tenant, uid))
    events = db.exec(
        select(AgentEvent)
        .join(ChatSession, ChatSession.id == AgentEvent.session_id)
        .where(
            ChatSession.user_id == uid,
            ChatSession.tenant_id == tenant,
            AgentEvent.tenant_id == tenant,
            AgentEvent.event_type == "llm_call_finished",
            AgentEvent.created_at >= start,
            AgentEvent.created_at < end,
        )
    )
    used = unknown = running = 0
    seen = set()
    pending = []
    corrections = {
        c.reference: c.tokens
        for c in db.exec(
            select(UsageCorrection).where(
                UsageCorrection.tenant == tenant, UsageCorrection.owner == uid
            )
        )
    }
    for row in events:
        event = row.payload_json
        if event.get("meter_id"):
            continue
        key = event.get("call_id") or event.get("request_id")
        if isinstance(key, str) and key:
            if key in seen:
                continue
            seen.add(key)
        ref = "event:" + row.id
        value = corrections.get(ref, count_tokens(event))
        if value is None:
            pending.append(dict(reference=ref, source="RC7", started=row.created_at))
            unknown += 1
        else:
            used += value
    for call in db.exec(
        select(TokenCall).where(
            TokenCall.tenant == tenant,
            TokenCall.owner == uid,
            TokenCall.started >= start,
            TokenCall.started < end,
        )
    ):
        ref = "call:" + call.id
        if call.state == "unknown" or (
            call.state == "running" and call.started < utc_now() - timedelta(hours=2)
        ):
            pending.append(dict(reference=ref, source=call.source, started=call.started))
        if call.state == "running":
            running += 1
        elif call.tokens is None:
            unknown += 1
        else:
            used += call.tokens
    return dict(
        pending=pending,
        token_limit=quota.monthly_token_limit if quota else 0,
        used_tokens=used,
        unknown_calls=unknown,
        running_calls=running,
        month=start.strftime("%Y-%m"),
    )


def check(db, user, aid=None):
    if aid and not allowed_agent(db, user.tenant_id, user.id, aid):
        raise HTTPException(403, "此员工不可用")
    quota = db.get(UserQuota, (user.tenant_id, user.id))
    if user.role == "admin" or not quota or not quota.monthly_token_limit:
        return False
    current = usage(db, user.tenant_id, user.id)
    if current["used_tokens"] >= quota.monthly_token_limit:
        raise HTTPException(429, "本月 Token 已用尽")
    if current["unknown_calls"]:
        raise HTTPException(429, "有调用用量待核对，请联系管理员")
    return True


def reserve(tenant, uid, source, aid=None, *, bind=None):
    with Session(bind or engine) as db:
        user = db.get(User, uid)
        if not user or user.tenant_id != tenant:
            raise HTTPException(403, "账号不可用")
        # Harness also supports registered external staff with no local profile.
        # Their identity and scope have already been checked by authorize_staff.
        if source == "harness" and aid and db.get(AgentProfile, aid) is None:
            aid = None
        call = TokenCall(tenant=tenant, owner=uid, source=source)
        if check(db, user, aid):
            call.slot = uid + ":" + call.started.strftime("%Y-%m")
        key = call.id
        db.add(call)
        try:
            db.flush()
            # Re-read after winning the unique slot. A previous request may have
            # settled between the initial quota check and this insert.
            if call.slot:
                check(db, user, aid)
            db.commit()
        except IntegrityError as exc:
            raise HTTPException(429, "该账号已有调用正在计量") from exc
        return key


def settle(key, data, *, bind=None):
    tokens = count_tokens(data)
    with Session(bind or engine) as db:
        db.execute(
            update(TokenCall)
            .where(TokenCall.id == key, TokenCall.state == "running")
            .values(state="reported" if tokens is not None else "unknown", tokens=tokens, slot=None)
        )
        db.commit()


def account(db, actor, uid):
    ensure_tenant_admin(actor.tenant_id, actor)
    row = db.get(User, uid)
    if not row or row.tenant_id != actor.tenant_id:
        raise HTTPException(404, "账号不存在")
    return row


def profiles(db, tenant):
    return db.exec(
        select(AgentProfile).where(AgentProfile.tenant_id == tenant).order_by(AgentProfile.id)
    ).all()


@router.get("/permissions")
def permissions(
    user_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    target = account(db, user, user_id)
    rows = profiles(db, user.tenant_id)
    return dict(
        **usage(db, user.tenant_id, user_id),
        exempt=target.role == "admin",
        agents=[
            dict(id=a.id, name=a.name, is_dify=(a.metadata_json or {}).get("runtime") == "dify")
            for a in rows
        ],
        hidden_agent_ids=[a.id for a in rows if hidden(a, user_id)],
    )


class Visibility(BaseModel):
    hidden_agent_ids: set[str]


@router.put("/visibility")
def visibility(
    user_id: str,
    body: Visibility,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    account(db, user, user_id)
    rows = profiles(db, user.tenant_id)
    if body.hidden_agent_ids - {a.id for a in rows}:
        raise HTTPException(422, "员工不属于当前租户")
    for a in rows:
        meta = a.metadata_json or {}
        ids = meta.get("hidden_user_ids", [])
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise HTTPException(409, "员工显隐记录异常")
        if (user_id in ids) == (a.id in body.hidden_agent_ids):
            continue
        changed = [i for i in ids if i != user_id] if user_id in ids else [*ids, user_id]
        if (
            db.execute(
                update(AgentProfile)
                .where(AgentProfile.id == a.id, AgentProfile.updated_at == a.updated_at)
                .values(metadata_json={**meta, "hidden_user_ids": changed}, updated_at=utc_now())
            ).rowcount
            != 1
        ):
            raise HTTPException(409, "员工配置已变更，请刷新")
    record_change(db, user, user_id, "account.visibility")
    db.commit()
    return {"ok": True}


class Limit(BaseModel):
    monthly_token_limit: int = Field(strict=True, ge=0, le=9007199254740991)


@router.put("/quota")
def quota(
    user_id: str,
    body: Limit,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    account(db, user, user_id)
    db.merge(
        UserQuota(
            tenant_id=user.tenant_id, user_id=user_id, monthly_token_limit=body.monthly_token_limit
        )
    )
    record_change(db, user, user_id, "account.quota:" + str(body.monthly_token_limit))
    db.commit()
    return body


class Reset(BaseModel):
    password: str = Field(min_length=12, max_length=128)


@router.post("/reset-password")
def reset(
    user_id: str,
    body: Reset,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    from app.api.auth import UserUpdateRequest, update_user

    target = account(db, user, user_id)
    if target.source != "web" or body.password.strip() != body.password:
        raise HTTPException(422, "仅本地账号可重置，密码首尾不能有空白")
    record_change(db, user, user_id, "account.password_reset")
    update_user(
        user_id, UserUpdateRequest(tenant_id=user.tenant_id, password=body.password), user, db
    )
    return {"ok": True}


class Correction(BaseModel):
    reference: str
    tokens: int = Field(strict=True, ge=0, le=9007199254740991)


@router.post("/reconcile")
def reconcile(
    user_id: str,
    body: Correction,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    account(db, user, user_id)
    tenant = user.tenant_id
    pending = usage(db, tenant, user_id)["pending"]
    if not any(item["reference"] == body.reference for item in pending):
        raise HTTPException(409, "无匹配的待核对调用")
    if body.reference.startswith("call:"):
        if (
            db.execute(
                update(TokenCall)
                .where(
                    TokenCall.id == body.reference[5:],
                    TokenCall.tenant == tenant,
                    TokenCall.owner == user_id,
                    TokenCall.state.in_(["unknown", "running"]),
                )
                .values(state="corrected", tokens=body.tokens, slot=None)
            ).rowcount
            != 1
        ):
            raise HTTPException(409, "调用状态已变化")
    db.add(
        UsageCorrection(
            reference=body.reference,
            actor=user.id,
            tenant=tenant,
            owner=user_id,
            tokens=body.tokens,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        raise HTTPException(409, "请勿重复补录") from exc
    return {"ok": True}
