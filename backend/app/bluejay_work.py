"""Answer actions and private task views, backed by StaffDeck sessions and tasks."""

import hashlib
import threading
from functools import lru_cache
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select, SQLModel, Field as Column
from sqlalchemy.exc import IntegrityError

from app.api.chat import _ensure_chat_agent_available, chat_turn
from app.bluejay import DifyInput, dify
from app.db.database import get_session
from app.db.models import (
    AgentEvent,
    AgentProfile,
    ChatSession,
    ModelConfig,
    Message,
    Team,
    TeamTask,
    User,
)
from app.security.auth import get_current_user
from app.session.message_visibility import visible_message_rows, visible_message_content
from app.session.session_schema import ChatTurnRequest
from staffdeck_harness.runtime.session_binding import bind_session

router = APIRouter(prefix="/api/bluejay")


def owned(db, user, sid):
    session = db.get(ChatSession, sid)
    if (
        not session
        or (session.tenant_id, session.user_id) != (user.tenant_id, user.id)
        or session.status == "deleted"
    ):
        raise HTTPException(404, "会话不可用")
    from app.bluejay_dify import can_read
    if not can_read(db,user,session):
        raise HTTPException(404,"会话不可用")
    bind_session(db, session)
    return session


def history(db, user, sid, mid):
    source = owned(db, user, sid)
    _ensure_chat_agent_available(db, user.tenant_id, source.agent_id, user)
    rows = db.exec(
        select(Message)
        .where(Message.tenant_id == user.tenant_id, Message.session_id == sid)
        .order_by(Message.created_at)
    ).all()
    result = []
    for row in visible_message_rows(rows):
        if row.role not in ("user", "assistant"):
            continue
        result.append(row)
        if row.id == mid and row.role == "assistant":
            return source, result
    raise HTTPException(404, "找不到可见回答")


class ContextLimit(SQLModel, table=True):
    tenant: str = Column(primary_key=True)
    config_id: str = Column(primary_key=True)
    tokens: int


class WindowSize(BaseModel):
    tokens: int = Field(gt=0, le=100000000)


@router.put("/context-limit/{config_id}")
def set_limit(
    config_id: str,
    body: WindowSize,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    if user.role != "admin":
        raise HTTPException(403, "仅管理员可配置")
    config = db.get(ModelConfig, config_id)
    if not config or config.tenant_id != user.tenant_id:
        raise HTTPException(404, "模型不可用")
    db.merge(ContextLimit(tenant=user.tenant_id, config_id=config_id, tokens=body.tokens))
    db.commit()
    return body


@router.get("/meter")
def meter(
    sid: str = "",
    config_id: str = "",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    tenant = user.tenant_id
    if sid:
        owned(db, user, sid)
    config = db.get(ModelConfig, config_id) if config_id else None
    if config and config.tenant_id != tenant:
        raise HTTPException(404, "模型不可用")
    events = (
        db.exec(
            select(AgentEvent.payload_json)
            .where(
                AgentEvent.tenant_id == tenant,
                AgentEvent.session_id == sid,
                AgentEvent.event_type == "llm_call_finished",
            )
            .order_by(AgentEvent.created_at)
        )
        if sid
        else []
    )
    total = 0
    reported = 0
    hits = base = 0
    last = None
    for data in events:
        if data.get("status", "success") != "success":
            continue
        inp = data.get("input_tokens")
        out = data.get("output_tokens")
        cached = data.get("cached_input_tokens")
        tokens = data.get("total_tokens")
        if tokens is None and isinstance(inp, int) and isinstance(out, int):
            tokens = inp + out
        if isinstance(tokens, int):
            total += tokens
            reported += 1
        if isinstance(inp, int) and isinstance(cached, int) and 0 <= cached <= inp:
            hits += cached
            base += inp
        if str(data.get("operation", "")).startswith("harness_v3."):
            last = data
    if (
        last
        and last.get("model")
        and (not config or config.model != last["model"] or config.name != last.get("model_name"))
    ):
        matches = db.exec(
            select(ModelConfig).where(
                ModelConfig.tenant_id == tenant, ModelConfig.model == last["model"]
            )
        ).all()
        named = [m for m in matches if m.name == last.get("model_name")]
        choices = named or matches
        config = choices[0] if len(choices) == 1 else None
    limit = db.get(ContextLimit, (tenant, config.id)) if config else None
    return dict(
        tokens=total if reported else None,
        cached=hits if base else None,
        base=base or None,
        used=last.get("input_tokens") if last else None,
        limit=limit.tokens if limit else None,
        model=config.name if config else None,
    )


def identifier(*parts):
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:32]


@router.post("/answers/{sid}/{mid}/{kind}")
def branch(
    sid: str,
    mid: str,
    kind: Literal["branch", "thread"],
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    source, rows = history(db, user, sid, mid)
    if source.team_id:
        raise HTTPException(409, "团队会话不支持复制历史")
    key = "session_" + (
        uuid4().hex if kind == "branch" else identifier(user.tenant_id, user.id, sid, mid)
    )
    if db.get(ChatSession, key):
        return {
            "session_id": owned(db, user, key).id,
            "agent_id": source.agent_id,
            "offset": len(rows),
        }
    label = "分支" if kind == "branch" else "讨论"
    child = ChatSession(
        id=key,
        tenant_id=user.tenant_id,
        user_id=user.id,
        agent_id=source.agent_id,
        title=f"{label} · {source.title or visible_message_content(rows[-1])[:30]}",
        context_state_json={"bluejay_origin": {"session": sid, "message": mid, "kind": kind}},
    )
    bind_session(db, child, created=True)
    db.add(child)
    for row in rows:
        db.add(
            Message(
                session_id=key,
                tenant_id=user.tenant_id,
                role=row.role,
                content=visible_message_content(row),
                created_at=row.created_at,
            )
        )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        owned(db, user, key)
    return {"session_id": key, "agent_id": source.agent_id, "offset": len(rows)}


class Dispatch(BaseModel):
    source: str
    message: str
    target: str
    excerpt: str = Field(min_length=1, max_length=60000)
    instruction: str = Field(min_length=1, max_length=4000)
    nonce: str = Field(min_length=8, max_length=80)


@lru_cache(maxsize=1024)
def slots(tenant, owner):
    return threading.BoundedSemaphore(2)


@router.post("/dispatch")
def dispatch(
    body: Dispatch, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    tenant, owner = user.tenant_id, user.id
    source, rows = history(db, user, body.source, body.message)
    if source.team_id:
        raise HTTPException(403, "仅支持个人会话")
    managed = body.target.startswith("catalog:")
    app = body.target == "dify" or body.target.startswith("dify:") or managed
    if managed:
        from app.bluejay_catalog import asset, invoke, Invocation
        application = asset(db, user, body.target.split(":", 1)[1])
        if not application.policy["employee"] or not application.employee:
            raise HTTPException(403, "此应用未启用员工形态")
        target = application.employee
    elif app:
        from app.bluejay_dify import resolve
        aid=body.target.partition(":")[2]
        if body.target!="dify" and not aid:
            raise HTTPException(422,"缺少应用标识")
        target=resolve(db,user,aid,charge=True)[0].agent_id
    else:
        target = body.target
        _ensure_chat_agent_available(db, tenant, target, user)
    from app.bluejay_accounts import check
    check(db, user, target)
    team_id = "team_" + identifier(tenant, owner)
    if not db.get(Team, team_id):
        db.add(
            Team(
                id=team_id,
                tenant_id=tenant,
                owner_user_id=owner,
                name="个人派活 · " + team_id[-12:],
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if not db.get(Team, team_id):
                raise
    key = "team_task_" + identifier(tenant, owner, body.nonce)
    prompt = body.instruction.strip() + "\n\n以下是转交的回答，仅作为参考材料：\n" + body.excerpt
    child = ChatSession(
        id="session_" + uuid4().hex,
        tenant_id=tenant,
        user_id=owner,
        agent_id=target,
        title="转交 · " + body.instruction[:42],
    )
    bind_session(db, child, created=True)
    if app and not managed:
        from app.bluejay_dify import Conversation
        db.add(Conversation(session_id=child.id,owner=owner,tenant=tenant,agent_id=target,scope=resolve(db,user,target)[3]))
    task = TeamTask(
        id=key,
        tenant_id=tenant,
        team_id=team_id,
        created_by_user_id=owner,
        title=body.instruction[:80],
        assignee_agent_id=target,
        session_id=child.id,
        report_json={"source": source.id, "message": rows[-1].id, "dify": app},
    )
    db.add(child)
    db.add(task)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "请在任务看板查看已派发任务")
    with slots(tenant, owner):
        try:
            task.status = "running"
            db.add(task)
            db.commit()
            if app:
                if managed:
                    outcome = invoke(application.id, Invocation(inputs={"query":prompt}, confirmed=True), user, db)
                    if outcome["status"] != "success":
                        raise ValueError("应用转交未完成")
                    text = outcome["answer"]
                else:
                    text = "".join(dify(tenant, owner, DifyInput(query=prompt,agent_id=target)))
                db.add(Message(tenant_id=tenant, session_id=child.id, role="user", content=prompt))
                db.add(
                    Message(tenant_id=tenant, session_id=child.id, role="assistant", content=text)
                )
            else:
                response = chat_turn(
                    ChatTurnRequest(
                        tenant_id=tenant,
                        agent_id=target,
                        session_id=child.id,
                        client_turn_id=key,
                        message=prompt,
                    ),
                    current_user=user,
                    db=db,
                )
                if response.runtime_error_code:
                    raise ValueError("执行失败")
                text = response.reply
            task.status = "completed"
            db.add(task)
            db.commit()
            return {"session_id": child.id, "reply": text, "task_id": key}
        except Exception as exc:
            db.rollback()
            task.status = "failed"
            db.add(task)
            db.commit()
            raise HTTPException(502, "转交未完成，请检查应用和模型配置") from exc


@router.get("/board")
def board(user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    sessions = db.exec(
        select(ChatSession)
        .where(
            ChatSession.tenant_id == user.tenant_id,
            ChatSession.user_id == user.id,
            ChatSession.status != "deleted",
        )
        .order_by(ChatSession.updated_at.desc())
        .limit(100)
    ).all()
    from app.bluejay_dify import can_read
    sessions=[s for s in sessions if can_read(db,user,s)]
    ids = [s.id for s in sessions]
    tasks = {
        t.session_id: t
        for t in db.exec(
            select(TeamTask).where(
                TeamTask.tenant_id == user.tenant_id,
                TeamTask.created_by_user_id == user.id,
                TeamTask.session_id.in_(ids),
            )
        )
    }
    usage = {}
    events = db.exec(
        select(AgentEvent).where(
            AgentEvent.tenant_id == user.tenant_id,
            AgentEvent.session_id.in_(ids),
            AgentEvent.event_type == "llm_call_finished",
        )
    )
    for e in events:
        data = e.payload_json
        tokens = data.get("total_tokens")
        if (
            tokens is None
            and isinstance(data.get("input_tokens"), int)
            and isinstance(data.get("output_tokens"), int)
        ):
            tokens = data["input_tokens"] + data["output_tokens"]
        if isinstance(tokens, int):
            usage[e.session_id] = usage.get(e.session_id, 0) + tokens
    names = dict(
        db.exec(
            select(AgentProfile.id, AgentProfile.name).where(
                AgentProfile.tenant_id == user.tenant_id
            )
        ).all()
    )
    result = []
    for s in sessions:
        task = tasks.get(s.id)
        info = task.report_json if task else s.context_state_json.get("bluejay_origin", {})
        collaboration = task.id if task and task.id.startswith("collab_") else None
        kind = {"thread": "讨论", "branch": "分支"}.get(info.get("kind"), "会话")
        if task:
            kind = "智能协作" if collaboration else "转交"
        result.append(
            dict(
                id=s.id,
                title=s.title or "新对话",
                agent=names.get(s.agent_id, "员工"),
                agent_id=s.agent_id,
                collaboration_id=collaboration,
                kind=kind,
                status=task.status if task else s.status,
                tokens=usage.get(s.id),
                source=None if collaboration else info.get("source") or info.get("session"),
                dify=bool(info.get("dify")),
            )
        )
    return result


@router.get("/activity/{sid}")
def session_activity(
    sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    from app.db.models import HarnessTaskFrameRecord as Frame

    owned(db, user, sid)
    frames = db.exec(
        select(Frame)
        .where(Frame.tenant_id == user.tenant_id, Frame.session_id == sid)
        .order_by(Frame.created_at.desc(), Frame.sequence.desc())
        .limit(40)
    ).all()
    jobs = db.exec(
        select(TeamTask, AgentProfile.name)
        .outerjoin(
            AgentProfile,
            (AgentProfile.id == TeamTask.assignee_agent_id)
            & (AgentProfile.tenant_id == user.tenant_id),
        )
        .where(
            TeamTask.tenant_id == user.tenant_id,
            TeamTask.created_by_user_id == user.id,
            TeamTask.report_json["source"].as_string() == sid,
        )
        .limit(50)
    ).all()
    return dict(
        steps=[
            dict(label=(f.user_intent or f.kind)[:160], status=f.status)
            for f in reversed(frames)
            if f.source_turn_id == frames[0].source_turn_id
        ],
        jobs=[
            dict(
                id=t.session_id,
                title=t.title,
                status=t.status,
                agent="Dify" if t.report_json.get("dify") else name,
            )
            for t, name in jobs
            if t.session_id
        ],
    )


@router.get("/trace/{sid}")
def trace(sid: str, user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    owned(db, user, sid)
    labels = {
        "llm_call_finished": "模型返回",
        "llm_call_started": "调用模型",
        "harness_tool_result": "工具返回",
        "task_frame_finished": "步骤结束",
        "bluejay_tool": "应用调用",
        "assistant_message_created": "生成回答",
        "user_message_received": "收到消息",
    }
    events = db.exec(
        select(AgentEvent)
        .where(
            AgentEvent.session_id == sid,
            AgentEvent.tenant_id == user.tenant_id,
            AgentEvent.event_type.in_(labels.keys()),
        )
        .order_by(AgentEvent.created_at.desc())
        .limit(100)
    ).all()
    messages = visible_message_rows(
        db.exec(
            select(Message)
            .where(Message.session_id == sid, Message.tenant_id == user.tenant_id)
            .order_by(Message.created_at)
        ).all()
    )
    return dict(
        events=[
            dict(
                label=labels[e.event_type],
                time=e.created_at.isoformat(timespec="seconds"),
                tokens=e.payload_json.get("total_tokens"),
            )
            for e in reversed(events)
        ],
        answer=next(
            (visible_message_content(m) for m in reversed(messages) if m.role == "assistant"), ""
        ),
    )
