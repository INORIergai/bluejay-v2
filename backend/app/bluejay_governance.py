"""Bluejay employee provisioning, personal Markdown skills and publication."""

import hashlib
import secrets
from typing import Literal
from uuid import uuid4

import yaml
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import SQLModel, Field as Column, select, Session
from sqlalchemy import update
from app.db.database import get_session
from app.db.models import User, AgentProfile, GeneralSkill
from app.security.auth import get_current_user, hash_password
from app.security.permissions import ensure_tenant_admin
from app.api.auth import _require_local_account_management
from app.agents.branching import (
    ensure_open_gallery_binding,
    ensure_private_resource_binding,
    mark_resource_open_gallery,
    mark_resource_private_for_agent,
)

router = APIRouter(prefix="/api/bluejay")


class SkillPublication(SQLModel, table=True):
    skill_id: str = Column(primary_key=True)
    tenant: str
    owner: str
    agent: str
    digest: str
    status: str
    reviewer: str | None = None


class SkillDraft(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    body: str = Field(min_length=1, max_length=30000)
    tags: list[str] = Field(default_factory=list, max_length=12)
    submit: bool = False


@router.post("/skills")
def create(
    body: SkillDraft, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    name = body.name.strip()
    if not name or not body.body.strip() or any(len(tag) > 40 for tag in body.tags):
        raise HTTPException(422, "技能名称、标签或正文无效")
    tenant = user.tenant_id
    aid = "agent_" + hashlib.sha256(f"{tenant}/{user.id}/personal-skills".encode()).hexdigest()[:32]
    agent = db.get(AgentProfile, aid)
    if not agent:
        agent = AgentProfile(
            id=aid,
            tenant_id=tenant,
            name="个人技能助手 · " + aid[-8:],
            metadata_json={
                "owner_user_id": user.id,
                "created_by_user_id": user.id,
                "role_name": "个人技能助手",
            },
        )
        db.add(agent)
        db.flush()
    if agent.metadata_json.get("owner_user_id") != user.id or agent.metadata_json.get(
        "published_to_gallery"
    ):
        raise HTTPException(409, "个人助手必须保持私有")
    slug = "personal-" + uuid4().hex
    meta = dict(
        id=slug,
        name=name,
        tags=body.tags,
        license="Internal",
        visibility="private",
        description=name,
    )
    markdown = "---\n" + yaml.safe_dump(meta, allow_unicode=True) + "---\n" + body.body.strip()
    skill = GeneralSkill(
        tenant_id=tenant,
        slug=slug,
        name=name,
        description=name,
        skill_markdown=markdown,
        skill_files_json=[{"path": "SKILL.md", "content": markdown}],
        status="published",
        permissions_json={"network": False, "python": False},
    )
    mark_resource_private_for_agent(skill, aid, {"creator_user_id": user.id, "tags": body.tags})
    db.add(skill)
    db.flush()
    ensure_private_resource_binding(
        db,
        tenant,
        aid,
        "general_skill",
        skill.id,
        "active",
        metadata_json=skill.metadata_json,
        revive=True,
    )
    db.add(
        SkillPublication(
            skill_id=skill.id,
            tenant=tenant,
            owner=user.id,
            agent=aid,
            digest=digest(skill),
            status="pending" if body.submit else "private",
        )
    )
    db.commit()
    return {"id": skill.id, "agent": aid}


def digest(skill):
    import json

    return hashlib.sha256(
        json.dumps(
            [skill.name, skill.skill_markdown, skill.skill_files_json, skill.permissions_json],
            sort_keys=True,
        ).encode()
    ).hexdigest()


@router.get("/skills")
def listing(user: User = Depends(get_current_user), db: Session = Depends(get_session)):
    rows = db.exec(
        select(SkillPublication, GeneralSkill)
        .join(GeneralSkill, GeneralSkill.id == SkillPublication.skill_id)
        .where(SkillPublication.tenant == user.tenant_id, GeneralSkill.tenant_id == user.tenant_id)
    ).all()
    official = db.exec(
        select(GeneralSkill).where(
            GeneralSkill.tenant_id == user.tenant_id, GeneralSkill.status == "published"
        )
    ).all()
    return [
        dict(
            id=s.id,
            name=s.name,
            body=s.skill_markdown,
            status="official",
            agent="",
            mine=False,
            review=False,
        )
        for s in official
        if s.metadata_json.get("bluejay_official")
        and s.metadata_json.get("scope") == "open_gallery"
    ] + [
        dict(
            id=s.id,
            name=s.name,
            body=s.skill_markdown,
            status=r.status,
            agent=r.agent,
            mine=user.id == r.owner,
            review=user.role == "admin" and r.status == "pending" and user.id != r.owner,
        )
        for r, s in rows
        if r.owner == user.id
        or r.status == "public"
        or (user.role == "admin" and r.status == "pending")
    ]


@router.post("/skills/{sid}/{action}")
def review(
    sid: str,
    action: Literal["submit", "approve", "reject"],
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    record = db.get(SkillPublication, sid)
    skill = db.get(GeneralSkill, sid)
    if (
        not record
        or not skill
        or record.tenant != user.tenant_id
        or skill.tenant_id != user.tenant_id
    ):
        raise HTTPException(404)
    previous = record.status
    if action == "submit":
        if record.owner != user.id or previous not in ("private", "rejected"):
            raise HTTPException(403)
        state = "pending"
    else:
        ensure_tenant_admin(user.tenant_id, user)
        if previous != "pending" or record.owner == user.id:
            raise HTTPException(403)
        state = "public" if action == "approve" else "rejected"
    if digest(skill) != record.digest:
        raise HTTPException(409, "内容已变化，请重新创建并审核")
    changed = db.execute(
        update(SkillPublication)
        .where(SkillPublication.skill_id == sid, SkillPublication.status == previous)
        .values(status=state, reviewer=None if action == "submit" else user.id)
    )
    if changed.rowcount != 1:
        raise HTTPException(409)
    if state == "public":
        skill.skill_markdown = skill.skill_markdown.replace(
            "visibility: private", "visibility: company", 1
        )
        skill.skill_files_json = [{"path": "SKILL.md", "content": skill.skill_markdown}]
        mark_resource_open_gallery(skill)
        db.add(skill)
        ensure_open_gallery_binding(
            db,
            user.tenant_id,
            "general_skill",
            skill.id,
            "active",
            metadata_json=skill.metadata_json,
            revive=True,
        )
    db.commit()
    return {"status": state}


class Employee(BaseModel):
    department: str = Field(default="", max_length=100)
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")
    display_name: str = Field(min_length=1, max_length=80)
    subject: str = Field(default="", max_length=255)


class Batch(BaseModel):
    employees: list[Employee] = Field(min_length=1, max_length=15000)
    departments_only: bool = False
    confirm: bool = False


class DirectoryIdentity(SQLModel, table=True):
    tenant: str = Column(primary_key=True)
    subject: str = Column(primary_key=True)
    issuer: str = Column(primary_key=True)
    user_id: str


@router.post("/hr")
def provision(
    batch: Batch, user: User = Depends(get_current_user), db: Session = Depends(get_session)
):
    import os

    _require_local_account_management()
    ensure_tenant_admin(user.tenant_id, user)
    issuer = os.getenv("BLUEJAY_OIDC_ISSUER", "")
    seen = set()
    subjects = set()
    if not batch.departments_only and len(batch.employees) > 500:
        raise HTTPException(422, "建号每批最多 500 人")
    accounts = {}
    for offset in range(0, len(batch.employees), 500):
        names = [item.username for item in batch.employees[offset:offset + 500]]
        for account in db.exec(select(User).where(User.tenant_id == user.tenant_id, User.username.in_(names))):
            accounts[account.username] = account
    skipped = []
    updated = []
    added = []
    for item in batch.employees:
        key = item.username.casefold()
        if key in seen or (item.subject and item.subject in subjects):
            raise HTTPException(409, "批次中存在重复工号或身份")
        seen.add(key)
        subjects.add(item.subject)
        if item.subject and (
            not issuer or db.get(DirectoryIdentity, (user.tenant_id, item.subject, issuer))
        ):
            raise HTTPException(409, "未配置 SSO 或身份已绑定")
        department = item.department.strip()
        existing = accounts.get(item.username)
        if batch.departments_only and not existing:
            skipped.append(item.username)
            continue
        if existing:
            if department and department != existing.department and existing.source == "web":
                updated.append(item.username)
                if batch.confirm:
                    existing.department = department
                    db.add(existing)
            else:
                skipped.append(item.username)
            continue
        added.append(item.username)
        if batch.confirm:
            row = User(
                tenant_id=user.tenant_id,
                username=item.username,
                display_name=item.display_name,
                department=department or None,
                role="member",
                password_hash=hash_password(secrets.token_urlsafe(48)),
            )
            db.add(row)
            if item.subject:
                db.add(
                    DirectoryIdentity(
                        tenant=user.tenant_id, subject=item.subject, issuer=issuer, user_id=row.id
                    )
                )
    if batch.confirm:
        db.commit()
    return dict(added=added, updated=updated, skipped=skipped, confirmed=batch.confirm)
