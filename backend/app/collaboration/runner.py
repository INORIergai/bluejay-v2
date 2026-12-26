"""One bounded job in the RC6 worker queue. Never keep a DB transaction across inference."""

import asyncio
from contextlib import nullcontext

from sqlmodel import Session

from app.db.models import AgentEvent, ChatSession, Message, TeamTask, User, utc_now

from . import gateway, jobs
from .artifacts import markdown
from .gateway import Blocked, Call
from .workflow import PARTS, Create, document, messages, validate_output


class Stopped(Exception):
    pass


def active(db: Session, key: str, status="running") -> TeamTask:
    root = jobs.lock_active(db, key, statuses=(status,))
    if root is None:
        raise Stopped
    return root


def permissions(db: Session, root: TeamTask):
    user = db.get(User, root.created_by_user_id)
    if user is None:
        raise Blocked("access", "账号已不可用，已停止协作。")
    return jobs.ensure_access(db, user, root, execute=True)


def reserve(db: Session, key: str, step: str, prompt: list[dict]) -> Call:
    root = active(db, key)
    tasks = jobs.children(db, root)
    task = tasks[step]
    if task.status != "pending":
        raise Blocked("state", "任务状态不一致，已阻止重复调用。")
    config = permissions(db, root)[task.assignee_agent_id]
    limit = {"edit": 6000, "plan": 2200, "review": 1800}.get(step, 2500)
    call = Call(config, prompt, min(limit, config.max_output_tokens))
    spent = sum(
        (t.report_json.get("tokens") or t.report_json.get("reserved", 0)) for t in tasks.values()
    )
    if spent + call.reserve > min(root.report_json["budget"], gateway.budget()):
        raise Blocked("budget", "本次任务的剩余预算不足，已保留此前结果。")
    task.status = "running"
    task.updated_at = utc_now()
    task.report_json = {**task.report_json, "reserved": call.reserve}
    db.add(task)
    db.add(
        AgentEvent(
            tenant_id=root.tenant_id,
            session_id=root.session_id,
            event_type="llm_call_started",
            payload_json={"task_id": task.id, "operation": "bluejay.collaboration"},
        )
    )
    jobs.audit(db, task, "started", actor="agent", reserved=call.reserve)
    db.commit()
    return call


def save(db: Session, key: str, step: str, output: dict, tokens: int, final: dict | None):
    root = active(db, key)
    permissions(db, root)
    task = jobs.children(db, root)[step]
    if task.status != "running":
        raise Stopped
    task.status = "completed"
    task.updated_at = utc_now()
    task.report_json = {**task.report_json, "value": jobs.pack(output)}
    jobs.account(db, root, task, tokens)
    jobs.audit(db, task, "completed", actor="agent", tokens=tokens)
    db.add(task)
    # Publish the last step and the final answer atomically. A concurrent stop
    # can win before this write, but cannot leave a "reviewed" cancelled job.
    if final is not None:
        finish(db, root, final)
    db.commit()


def finish(db: Session, root: TeamTask, doc: dict):
    chat = db.get(ChatSession, root.session_id)
    answer = Message(
        tenant_id=root.tenant_id,
        session_id=chat.id,
        role="assistant",
        content=markdown(doc, evidence=False),
        metadata_json={"bluejay_collaboration": root.id},
    )
    chat.title = doc["title"][:72]
    chat.updated_at = utc_now()
    job = jobs.set_status(db, root, "completed")
    job.final_message_id = answer.id
    root.review_json = {"verdict": doc["verdict"]}
    jobs.audit(db, root, "completed", verdict=doc["verdict"])
    db.add_all([root, chat, job, answer])


async def execute(services, key: str):
    def session():
        return services.session(None, purpose="bluejay-collaboration")

    with session() as db:
        root = active(db, key, "pending")
        permissions(db, root)
        data = jobs.unpack(root.report_json["input"])
        request = Create.model_validate(data["request"])
        revision = data["revision"]
        done = jobs.outputs(jobs.children(db, root))
        jobs.set_status(db, root, "running")
        jobs.audit(db, root, "started")
        db.commit()

    from app.bluejay_accounts import check, reserve as start_call, settle
    with session() as db:
        owner = db.get(User, db.get(TeamTask, key).created_by_user_id)
        limited = check(db, owner, jobs.OFFICE)
        tenant, uid, bind = owner.tenant_id, owner.id, db.get_bind()
    slots = asyncio.Semaphore(1 if limited else 2)

    async def perform(step: str):
        if step in done:
            return
        async with slots:
            tokens = None
            try:
                prompt = messages(step, request, done, revision)
                with session() as db:
                    call = reserve(db, key, step, prompt)
                    task = jobs.children(db, db.get(TeamTask, key))[step]
                    aid, task_id = task.assignee_agent_id, task.id
                meter = start_call(tenant, uid, "collaboration", aid, bind=bind)
                try:
                    with session() as db:
                        task = db.get(TeamTask, task_id)
                        active(db, key)
                        task.report_json = {**task.report_json, "meter_id": meter}
                        db.add(task)
                        db.commit()
                    response, tokens = await gateway.complete(call)
                except Blocked as error:
                    tokens = error.usage
                    raise
                finally:
                    settle(meter, {"total_tokens": tokens}, bind=bind)
                try:
                    value = validate_output(step, response, request, done, revision is not None)
                except ValueError:
                    raise Blocked(
                        "invalid_output", "模型输出格式或引文未通过校验，已停止。", tokens
                    ) from None
                final = document(request, {**done, step: value}) if step == "review" else None
                with session() as db:
                    save(db, key, step, value, tokens, final)
                done[step] = value
                return
            except Stopped:
                raise
            except Blocked as exc:
                error = exc
                if tokens is not None:
                    error.usage = tokens
            except Exception:  # noqa: BLE001 - never persist an exception containing user or model text
                error = Blocked("unavailable", "协作服务或授权不可用，已停止。", tokens)
            with session() as db:
                jobs.terminate(db, key, "failed", error, step)
            raise Stopped

    async def phases():
        await perform("plan")
        workers = [asyncio.create_task(perform(step)) for step in PARTS]
        try:
            await asyncio.gather(*workers)
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
        await perform("edit")
        await perform("review")

    work = asyncio.create_task(phases())
    try:
        while not work.done():
            if not (await asyncio.wait([work], timeout=0.5))[0]:
                with session() as db:
                    row = db.get(TeamTask, key)
                    if row is None or row.status != "running":
                        raise Stopped
        await work
    finally:
        if not work.done():
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)


def run(services, key: str):
    registry = getattr(services, "registry", None)
    try:
        with registry.work_lease() if registry else nullcontext():
            asyncio.run(execute(services, key))
        return
    except Stopped:
        return
    except Blocked as exc:
        error = exc
    except Exception:  # noqa: BLE001 - make unexpected worker failures terminal and redact details
        error = Blocked("unavailable", "运行或授权中断，请检查服务状态。")
    with services.session(None, purpose="bluejay-collaboration") as db:
        jobs.terminate(db, key, "failed", error)
