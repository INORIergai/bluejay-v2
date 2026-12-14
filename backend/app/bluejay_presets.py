"""First-install Bluejay profiles. The admin mount owns subsequent edits."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlmodel import Session, select

from app.agents.branching import ensure_private_resource_binding
from app.bluejay_manufacturing import MANUFACTURING
from app.db.models import AgentProfile, GeneralSkill

BUNDLE = Path(__file__).with_name("official_skills")
ENGINEER = "bluejay-fullstack-engineer"
OFFICE = "bluejay-office-assistant"
PRESETS = {
    **MANUFACTURING,
    ENGINEER: (
        "全栈代码应用开发工程师",
        "data-insight",
        "navy",
        "拆解需求、开发前后端应用、复现并修复缺陷，交付测试、代码评审和部署说明。",
        "engineering-workflow systematic-debugging test-driven-development code-review react-best-practices codebase-explainer",
        "唯一研发主干为 engineering-workflow。先澄清验收目标，缺陷先复现并定位根因。先写失败用例，在隔离分支或工作区内完成红绿重构和评审。检查权限边界和依赖配置合规性。用真实测试结果、变更说明与回滚步骤交付，禁止未经授权推送或合并。",
    ),
    OFFICE: (
        "企业全能办公助理",
        "project-board",
        "charcoal",
        "制作 Word、Excel、PPT 和 PDF，整理会议决议、行动项与跨部门协作计划。",
        "office-workflow docx xlsx pptx pdf meeting-notes task-management",
        "以 office-workflow 为主干。根据受众与用途选择对应文档技能。区分事实和推断，负责人及日期不明确时标为待确认。需要新建文件时调用沙箱 render_office 并核实产物。未实际生成文件不得声称已完成。发送、建单或改日程前确认目标和授权。",
    ),
}


def stage_bundle(root: Path, only=None):
    """Publish complete directories by same-volume rename, never replace local packages."""
    root = root.resolve(strict=True)
    for source in sorted(BUNDLE.glob("*/SKILL.md")):
        if only is not None and source.parent.name not in only:
            continue
        target = root / source.parent.name
        if target.exists() or target.is_symlink():
            if target.is_symlink() or target.resolve() != target or not target.is_dir():
                raise ValueError("Invalid official skill directory")
            continue
        with TemporaryDirectory(dir=root, prefix=".install-") as staging:
            package = Path(staging) / "package"
            package.mkdir()
            for name in ("SKILL.md", "LICENSE.txt"):
                item = source.parent / name
                if item.is_file():
                    shutil.copyfile(item, package / name)
            package.rename(target)


def initialize_presets(db: Session, root: Path, tenant: str):
    from app.bluejay import sync_skills

    workspace = db.get(AgentProfile, "bluejay-workspace")
    if not workspace or workspace.tenant_id != tenant:
        return
    owner = workspace.metadata_json["owner_user_id"]
    upgrade = (root / ".bluejay-presets-v1.json").exists()
    presets = MANUFACTURING if upgrade else PRESETS
    mark = root / ".bluejay-presets-v2.json"
    if mark.exists():
        return
    if not (BUNDLE / "office-workflow" / "SKILL.md").is_file():
        raise RuntimeError("Missing official skill bundle")
    for aid, (name, *_) in presets.items():
        current = db.get(AgentProfile, aid)
        if current and (
            current.tenant_id != tenant or not current.metadata_json.get("bluejay_preset")
        ):
            raise ValueError("Preset ID already in use")
        if db.exec(
            select(AgentProfile).where(
                AgentProfile.tenant_id == tenant, AgentProfile.name == name, AgentProfile.id != aid
            )
        ).first():
            raise ValueError("Preset name already in use")
    stage_bundle(
        root,
        {
            "quality-nonconformance",
            "inventory-demand-planning",
            "production-scheduling",
            "logistics-exception-management",
        }
        if upgrade
        else None,
    )
    sync_skills(root, tenant, db, commit=False)
    db.flush()
    skills = {
        s.slug: s
        for s in db.exec(
            select(GeneralSkill).where(
                GeneralSkill.tenant_id == tenant, GeneralSkill.status == "published"
            )
        )
        if s.metadata_json.get("bluejay_official")
    }
    for aid, (name, avatar, tone, about, defaults, instructions) in presets.items():
        if db.get(AgentProfile, aid):
            continue
        agent = AgentProfile(
            id=aid,
            tenant_id=tenant,
            name=name,
            description=about,
            persona_prompt=about
            + instructions
            + "只按当前任务加载所需技能。使用本人授权连接器。只操作当前会话工作区，越界写删通过 bluejay_export 请求本人确认。",
            metadata_json={
                "owner_user_id": owner,
                "created_by_user_id": owner,
                "role_name": name,
                "avatar_kind": "preset",
                "avatar_preset": avatar,
                "avatar_tone": tone,
                "avatar_text": name[0],
                "published_to_gallery": True,
                "bluejay_preset": True,
                "expertise_tags": list(
                    dict.fromkeys(
                        tag
                        for slug in defaults.split()
                        if slug in skills
                        for tag in skills[slug].metadata_json.get("tags", [])
                        if isinstance(tag, str)
                    )
                )[:5],
                "work_styles": ["核对原始资料", "分列事实与假设", "交付复核清单"]
                if aid in MANUFACTURING
                else [],
            },
        )
        db.add(agent)
        db.flush()
        for slug in defaults.split():
            if upgrade and slug not in skills:
                continue
            ensure_private_resource_binding(
                db,
                tenant,
                aid,
                "general_skill",
                skills[slug].id,
                metadata_json={"bluejay_default": True},
            )
    db.commit()
    with mark.open("x", encoding="utf8") as stream:
        json.dump({"tenant": tenant, "profiles": list(presets)}, stream)
