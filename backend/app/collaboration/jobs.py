"""Private ownership, durable state and redacted events on the existing StaffDeck tables."""

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.async_jobs import enqueue_async_job
from app.bluejay_presets import OFFICE
from app.db.models import (
    AgentEvent,
    ChatSession,
    Message,
    Team,
    TeamRun,
    TeamTask,
    User,
    new_id,
    utc_now,
)
from app.security.api_policy import resource_ref
from app.security.encryption import decrypt_secret, encrypt_secret
from app.security.module_policy import require_resource
from app.teams.service import PRIVATE_TEAM_PREFIX, record_task_event
from staffdeck_harness.runtime.services import runtime_services
from staffdeck_harness.runtime.session_binding import bind_session

from . import gateway
from .gateway import Blocked
from .workflow import PARTS, STEPS, TEMPLATES, Create, Revision, assignments, document, fragments

ACTIVE = ("pending", "running")


def digest(*values) -> str:
    return hashlib.sha256(
        json.dumps(values, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def pack(value) -> str:
    return encrypt_secret(json.dumps(value, ensure_ascii=False))


def unpack(value: str):
    try:
        return json.loads(decrypt_secret(value))
    except (ValueError, TypeError):
        raise Blocked("storage", "资料无法解密，请联系管理员核对原服务密钥。") from None


def area_id(user: User) -> str:
    return PRIVATE_TEAM_PREFIX + digest(user.tenant_id, user.id)[:32]


def audit(db: Session, row: TeamTask, event: str, *, actor: str = "system", **payload):
    record_task_event(
        db,
        task_id=row.id,
        team_id=row.team_id,
        actor_type=actor,
        actor_id=row.created_by_user_id
        if actor == "user"
        else row.assignee_agent_id
        if actor == "agent"
        else None,
        event_type="collaboration_" + event,
        payload=payload,
    )


def owned_query(user: User):
    return select(TeamTask).where(
        TeamTask.tenant_id == user.tenant_id,
        TeamTask.team_id == area_id(user),
        TeamTask.created_by_user_id == user.id,
        TeamTask.parent_task_id.is_(None),
    )


def owned(db: Session, user: User, key: str) -> TeamTask:
    root = db.exec(owned_query(user).where(TeamTask.id == key)).first()
    if not root:
        raise HTTPException(404, "找不到此协作任务。")
    return root


def ensure_access(db: Session, user: User, root: TeamTask, *, execute=False):
    team = db.get(Team, root.team_id)
    chat = db.get(ChatSession, root.session_id)
    if (
        not team
        or team.owner_user_id != user.id
        or root.team_id != area_id(user)
        or team.tenant_id != user.tenant_id
        or team.status != "active"
        or root.created_by_user_id != user.id
        or root.tenant_id != user.tenant_id
        or not chat
        or chat.user_id != user.id
        or chat.tenant_id != user.tenant_id
        or chat.status == "deleted"
        or chat.team_id
        or chat.agent_id != OFFICE
        or root.report_json["scope"] != digest(user.tenant_id, user.id, user.department)
    ):
        raise Blocked("access", "协作范围或原会话已变化，无法继续访问。")
    bind_session(db, chat)
    require_resource(
        user,
        resource_ref(db, user.tenant_id, "team", team.id),
        "use" if execute else "view",
        module="team",
        local_checked=True,
    )
    return gateway.authorize(db, user, root.report_json["mode"], execute=execute)


def children(db: Session, root: TeamTask) -> dict[str, TeamTask]:
    rows = db.exec(
        select(TeamTask).where(
            TeamTask.team_id == root.team_id,
            TeamTask.team_run_id == root.team_run_id,
            TeamTask.parent_task_id == root.id,
            TeamTask.tenant_id == root.tenant_id,
            TeamTask.created_by_user_id == root.created_by_user_id,
        )
    ).all()
    return {row.report_json["step"]: row for row in rows}


def outputs(steps: dict[str, TeamTask]) -> dict:
    return {
        name: unpack(s.report_json["value"])
        for name, s in steps.items()
        if s.status in ("completed", "reused")
    }


def brief(root: TeamTask) -> dict:
    return {
        "id": root.id,
        "mode": root.report_json["mode"],
        "status": root.status,
        "created_at": root.created_at.isoformat() + "Z",
        "session_id": root.session_id,
        "source": root.report_json.get("source"),
        "revision": root.report_json.get("section"),
        "verdict": root.review_json.get("verdict", "incomplete"),
        "reason": root.review_json.get("reason", ""),
        "code": root.review_json.get("code"),
    }


def detail(db: Session, user: User, root: TeamTask) -> dict:
    ensure_access(db, user, root)
    steps = children(db, root)
    data = unpack(root.report_json["input"])
    request = Create.model_validate(data["request"])
    done = outputs(steps)
    return {
        **brief(root),
        "goal": request.goal,
        "material": request.material,
        "fragments": fragments(request.material),
        "instruction": (data.get("revision") or {}).get("instruction"),
        "budget": root.report_json["budget"],
        "steps": [
            {
                "key": key,
                "role": steps[key].title,
                "agent": steps[key].assignee_agent_id,
                "status": steps[key].status,
                "tokens": steps[key].report_json.get("tokens"),
                "reserved": steps[key].report_json.get("reserved", 0),
            }
            for key in STEPS
        ],
        "document": document(request, done),
    }


def revision_data(db: Session, user: User, source: str, change: Revision):
    base = owned(db, user, source)
    ensure_access(db, user, base)
    if base.status != "completed" or base.report_json["mode"] != "writing":
        raise HTTPException(409, "只有已完成复核的写作任务可以局部重写。")
    original = Create.model_validate(unpack(base.report_json["input"])["request"])
    request = original.model_copy(update={"request_id": change.request_id})
    done = outputs(children(db, base))
    # Reuse the editor's published wording rather than the initial unedited drafts.
    final = document(original, done)
    reused = {"plan": done["plan"]}
    for key, section in zip(PARTS, final["sections"], strict=True):
        if section["index"] != change.section:
            reused[key] = {**done[key], "body": section["body"]}
    revision = {
        "previous": final["sections"][change.section - 1]["body"],
        "instruction": change.instruction,
    }
    return request, reused, revision


def submit(db: Session, user: User, body: Create | Revision, source: str | None = None) -> dict:
    from .runner import run

    from app.bluejay_accounts import check
    tid = area_id(user)
    key = "collab_" + digest(tid, body.request_id)[:32]
    fingerprint = digest(source, body.model_dump())
    tenant, uid = user.tenant_id, user.id
    if isinstance(body, Revision):
        request, reused, revision = revision_data(db, user, source, body)
    else:
        request, reused, revision = body, {}, None

    check(db, user, OFFICE)
    # Serialize admission on a private team row, including concurrent first requests.
    for attempt in range(2):
        try:
            db.exec(
                update(Team)
                .where(Team.id == tid, Team.owner_user_id == uid, Team.tenant_id == tenant)
                .values(updated_at=utc_now())
            )
            if not db.get(Team, tid):
                db.add(
                    Team(
                        id=tid, tenant_id=tenant, owner_user_id=uid, name="个人协作 · " + tid[-16:]
                    )
                )
                db.flush()
            duplicate = db.exec(owned_query(user).where(TeamTask.id == key)).first()
            if duplicate:
                if duplicate.report_json["fingerprint"] != fingerprint:
                    raise HTTPException(409, "本次请求编号已用于其他内容。")
                ensure_access(db, user, duplicate)
                return brief(duplicate)
            if db.exec(owned_query(user).where(TeamTask.status.in_(ACTIVE))).first():
                raise HTTPException(409, "已有协作任务在进行，请查看进度或先停止它。")
            name = TEMPLATES[request.mode].name + (
                f" · 重写第 {body.section} 章" if revision else ""
            )
            session = ChatSession(
                id=new_id("session"),
                tenant_id=tenant,
                user_id=uid,
                agent_id=OFFICE,
                title=name,
                context_state_json={"bluejay_collaboration": key},
            )
            bind_session(db, session, created=True)
            origin = Message(
                tenant_id=tenant, session_id=session.id, role="user", content=request.goal
            )
            job = TeamRun(
                team_id=tid,
                tenant_id=tenant,
                created_by_user_id=uid,
                status="pending",
                tl_session_id=session.id,
                source_turn_id=origin.id,
            )
            root = TeamTask(
                id=key,
                team_id=tid,
                tenant_id=tenant,
                team_run_id=job.id,
                source_turn_id=origin.id,
                created_by_user_id=uid,
                title=name,
                assignee_agent_id=OFFICE,
                session_id=session.id,
                report_json={
                    "input": pack({"request": request.model_dump(), "revision": revision}),
                    "fingerprint": fingerprint,
                    "scope": digest(tenant, uid, user.department),
                    "mode": request.mode,
                    "budget": gateway.budget(),
                    "source": source,
                    "section": body.section if revision else None,
                },
            )
            db.add_all([session, origin, job, root])
            db.flush()
            ensure_access(db, user, root, execute=True)
            for step, role in assignments(request.mode).items():
                task = TeamTask(
                    team_id=tid,
                    tenant_id=tenant,
                    team_run_id=job.id,
                    parent_task_id=key,
                    title=role.title,
                    created_by_user_id=uid,
                    assignee_agent_id=role.agent,
                    status="reused" if step in reused else "pending",
                    report_json={
                        "step": step,
                        **({"value": pack(reused[step])} if step in reused else {}),
                    },
                )
                db.add(task)
                if step in reused:
                    audit(db, task, "reused", source=source)
            audit(db, root, "submitted", actor="user", mode=request.mode, source=source)
            answer = brief(root)
            services = runtime_services(db)
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if attempt:
                raise HTTPException(409, "协作范围冲突，请刷新任务列表。") from None

    try:
        enqueue_async_job("bluejay.collaboration", run, services, key)
    except RuntimeError:
        terminate(db, key, "failed", Blocked("queue", "任务未能入队，请稍后重试。"))
        raise HTTPException(503, "任务未能入队，请稍后重试。") from None
    return answer


def lock_active(db: Session, key: str, *, statuses=ACTIVE) -> TeamTask | None:
    result = db.exec(
        update(TeamTask)
        .where(
            TeamTask.id == key,
            TeamTask.team_id.startswith(PRIVATE_TEAM_PREFIX),
            TeamTask.parent_task_id.is_(None),
            TeamTask.status.in_(statuses),
        )
        .values(version=TeamTask.version + 1, updated_at=utc_now())
    )
    if result.rowcount != 1:
        db.rollback()
        return None
    return db.get(TeamTask, key, populate_existing=True)


def set_status(db: Session, root: TeamTask, status: str, error: str | None = None):
    run = db.get(TeamRun, root.team_run_id)
    root.status = run.status = status
    root.updated_at = run.updated_at = utc_now()
    if status not in ACTIVE:
        run.completed_at = run.updated_at
    run.error = error
    db.add_all([root, run])
    return run


def account(db: Session, root: TeamTask, task: TeamTask, tokens: int | None):
    task.report_json = {**task.report_json, "tokens": tokens}
    db.add(
        AgentEvent(
            tenant_id=root.tenant_id,
            session_id=root.session_id,
            event_type="llm_call_finished",
            payload_json={
                "operation": "bluejay.collaboration",
                "meter_id": task.report_json.get("meter_id"),
                "task_id": task.id,
                "agent_id": task.assignee_agent_id,
                "total_tokens": tokens,
                "status": "success" if task.status == "completed" else task.status,
            },
        )
    )


def terminate(db: Session, key: str, status: str, error: Blocked, failed_step: str | None = None):
    """A conditional write wins against late model results, duplicate clicks and startup recovery."""
    root = lock_active(db, key)
    if not root:
        return
    set_status(db, root, status, error.code)
    root.review_json = {"code": error.code, "reason": error.message}
    for step, task in children(db, root).items():
        if task.status not in ACTIVE:
            continue
        started = task.status == "running"
        task.status = (
            "failed"
            if step == failed_step
            else "cancelled"
            if started or status == "cancelled"
            else "skipped"
        )
        task.updated_at = utc_now()
        if started:
            account(db, root, task, error.usage if step == failed_step else None)
        audit(db, task, task.status, code=error.code)
        db.add(task)
    audit(db, root, status, actor="user" if status == "cancelled" else "system", code=error.code)
    db.commit()


def recover(db: Session):
    ids = db.exec(
        select(TeamTask.id).where(
            TeamTask.team_id.startswith(PRIVATE_TEAM_PREFIX),
            TeamTask.parent_task_id.is_(None),
            TeamTask.status.in_(ACTIVE),
        )
    ).all()
    for key in ids:
        terminate(
            db,
            key,
            "failed",
            Blocked("interrupted", "服务重启，已保留已完成部分，未重新调用模型。"),
        )
