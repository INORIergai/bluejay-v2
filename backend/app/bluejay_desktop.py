"""Opt-in personal worktree snapshots. Never dispatch work to a device."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, Text
from sqlmodel import Field as DBField
from sqlmodel import Session, SQLModel, select

from app.db.database import get_session
from app.db.models import User
from app.security.auth import get_current_user
from app.security.encryption import decrypt_secret, encrypt_secret

router = APIRouter(prefix="/api/bluejay/desktop")


class DesktopSnapshot(SQLModel, table=True):
    tenant: str = DBField(primary_key=True)
    owner: str = DBField(primary_key=True)
    task: str = DBField(primary_key=True)
    updated: str
    payload: str = DBField(sa_column=Column(Text, nullable=False))


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    title: str = Field(min_length=1, max_length=100)
    target: str = Field(min_length=1, max_length=255)
    state: Literal["开发中", "需修改", "待审阅", "已合并"]
    base: str = Field(pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    tip: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}([a-f0-9]{24})?$")
    patch: str = Field(max_length=500000)
    clean: bool = False


@router.put("/snapshots")
def save_snapshot(
    body: Snapshot,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_session)],
):
    key = (user.tenant_id, user.id, str(body.id))
    if not db.get(DesktopSnapshot, key):
        existing = db.exec(
            select(DesktopSnapshot.task)
            .where(
                DesktopSnapshot.tenant == user.tenant_id,
                DesktopSnapshot.owner == user.id,
            )
            .limit(100)
        ).all()
        if len(existing) >= 100:
            raise HTTPException(409, "个人快照数量已达上限")
    db.merge(
        DesktopSnapshot(
            tenant=key[0],
            owner=key[1],
            task=key[2],
            updated=datetime.now(UTC).isoformat(),
            payload=encrypt_secret(body.model_dump_json()),
        )
    )
    db.commit()
    return {"saved": True}


@router.get("/snapshots")
def list_snapshots(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_session)],
):
    rows = db.exec(
        select(DesktopSnapshot)
        .where(
            DesktopSnapshot.tenant == user.tenant_id,
            DesktopSnapshot.owner == user.id,
        )
        .order_by(DesktopSnapshot.updated.desc())
        .execution_options(yield_per=5)
    )
    result = []
    for row in rows:
        snapshot = Snapshot.model_validate_json(decrypt_secret(row.payload))
        result.append({**snapshot.model_dump(exclude={"patch"}), "updated": row.updated})
    return result


@router.get("/snapshots/{task}")
def read_snapshot(
    task: UUID,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_session)],
):
    row = db.get(DesktopSnapshot, (user.tenant_id, user.id, str(task)))
    if not row:
        raise HTTPException(404, "快照不可用")
    return Snapshot.model_validate_json(decrypt_secret(row.payload))
