"""Employee only. Neither tenant, user, role, model nor endpoint is client-selectable."""

from typing import Annotated, Literal
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, LargeZipFile
from zlib import error as ZlibError

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from sqlmodel import Session

from app.bluejay_catalog import audit
from app.db.database import get_session
from app.db.models import TeamTask, User
from app.security.auth import get_current_user
from staffdeck_harness.contracts.errors import ModuleSdkError

from . import artifacts, gateway, jobs
from .workflow import TEMPLATES, Create, Revision

Actor = Annotated[User, Depends(get_current_user)]
Database = Annotated[Session, Depends(get_session)]


def boundary(user: Actor, db: Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        yield
    except (gateway.Blocked, ModuleSdkError) as exc:
        db.rollback()
        code = exc.code if isinstance(exc, gateway.Blocked) else "runtime"
        audit(db, user, "collaboration", "collaboration_denied_" + code)
        db.commit()
        message = (
            exc.message if isinstance(exc, gateway.Blocked) else "当前会话来源或运行模块不可用。"
        )
        raise HTTPException(403, message) from None


router = APIRouter(prefix="/api/bluejay/collaboration", dependencies=[Depends(boundary)])


@router.get("/availability")
def availability(user: Actor, db: Database):
    enabled = gateway.enabled() and gateway.team_module_enabled(db)
    return {
        "enabled": enabled,
        "history": db.exec(jobs.owned_query(user).limit(1)).first() is not None,
    }


@router.get("")
def overview(user: Actor, db: Database):
    rows = db.exec(jobs.owned_query(user).order_by(TeamTask.created_at.desc()).limit(50)).all()
    templates = []
    if gateway.enabled():
        for key, template in TEMPLATES.items():
            reason = ""
            try:
                gateway.authorize(db, user, key)
            except gateway.Blocked as exc:
                reason = exc.message
            templates.append(
                {
                    "mode": key,
                    "name": template.name,
                    "notice": template.notice,
                    "reason": reason,
                    "roles": [a.title for a in template.roles],
                }
            )
    return {
        "enabled": gateway.enabled(),
        "budget": gateway.budget() if gateway.enabled() else None,
        "templates": templates,
        "jobs": [jobs.brief(row) for row in rows],
    }


@router.post("/material")
def material(file: UploadFile, user: Actor, db: Database):
    gateway.authorize(db, user, "writing")
    try:
        data = file.file.read(artifacts.UPLOAD_LIMIT + 1)
        return {"text": artifacts.read_material(file.filename or "", data)}
    except (
        ValueError,
        KeyError,
        RuntimeError,
        OSError,
        ParseError,
        BadZipFile,
        LargeZipFile,
        ZlibError,
        EOFError,
    ):
        raise HTTPException(
            422, "无法读取。请使用 2 MB 内的 UTF-8 文本或 Word 正文，最多 12000 字、120 段。"
        ) from None


@router.post("", status_code=202)
def create(body: Create, user: Actor, db: Database):
    return jobs.submit(db, user, body)


@router.get("/{key}")
def read(key: str, user: Actor, db: Database):
    return jobs.detail(db, user, jobs.owned(db, user, key))


@router.post("/{key}/revise", status_code=202)
def revise(key: str, body: Revision, user: Actor, db: Database):
    return jobs.submit(db, user, body, key)


@router.post("/{key}/stop")
def stop(key: str, user: Actor, db: Database):
    root = jobs.owned(db, user, key)
    if root.status in jobs.ACTIVE:
        jobs.terminate(
            db,
            root.id,
            "cancelled",
            gateway.Blocked(
                "stopped", "已停止后续工作。在途请求已中断，实际用量以模型服务记录为准。"
            ),
        )
    db.expire_all()
    return jobs.brief(jobs.owned(db, user, key))


@router.get("/{key}/export/{kind}")
def export(key: str, kind: Literal["docx", "md"], user: Actor, db: Database):
    data = read(key, user, db)
    doc = data["document"]
    if data["status"] in jobs.ACTIVE or not doc["sections"]:
        raise HTTPException(409, "暂无可下载的正文。")
    word = kind == "docx"
    name = "report" if doc["verdict"] == "checked" else "draft"
    return Response(
        artifacts.word(doc) if word else artifacts.markdown(doc),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if word
        else "text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.{kind}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
