from io import BytesIO
from zipfile import ZipFile

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.bluejay_presets import PRESETS, initialize_presets
from app.db.models import AgentProfile, AgentResourceBinding, GeneralSkill
from app.harness.contracts import HarnessToolContext
from app.harness.errors import HarnessExecutionError
from app.harness.filesystem import render_office
from app.harness.office import OfficeFile


def test_official_presets(tmp_path):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            AgentProfile(
                id="bluejay-workspace",
                tenant_id="demo",
                name="通用工作区",
                metadata_json={"owner_user_id": "admin"},
            )
        )
        db.add(AgentProfile(id="overall", tenant_id="demo", name="公共", is_overall=True))
        db.commit()
        initialize_presets(db, tmp_path, "demo")
        rows = db.exec(select(GeneralSkill)).all()
        assert len(rows) == 33
        assert all(row.metadata_json["scope"] == "open_gallery" for row in rows)
        for aid, (_, _, _, _, defaults, _) in PRESETS.items():
            assert db.get(AgentProfile, aid).metadata_json["published_to_gallery"]
            bindings = db.exec(
                select(AgentResourceBinding).where(AgentResourceBinding.agent_id == aid)
            ).all()
            assert {b.resource_id for b in bindings} == {
                row.id for row in rows if row.slug in defaults.split()
            }
        controls = tmp_path / "docx" / "SKILL.md"
        controls.write_text("管理员自定义", encoding="utf8")
        bindings[0].status = "deleted"
        db.add(bindings[0])
        db.commit()
        initialize_presets(db, tmp_path, "demo")
        assert controls.read_text(encoding="utf8") == "管理员自定义"
        assert bindings[0].status == "deleted"


@pytest.mark.parametrize("ext", ["docx", "xlsx", "pptx", "pdf"])
def test_office_renderer(tmp_path, ext):
    ctx = HarnessToolContext(run_id="test", workspace_root=tmp_path)
    fields = (
        {"columns": ["编号", "值"], "rows": [["001", "=1+2"]]}
        if ext == "xlsx"
        else {"sections": [{"heading": "摘要", "paragraphs": ["正文"]}]}
    )
    data = OfficeFile(path="test." + ext, title="标题", **fields)
    info = render_office(ctx, data)
    stream = BytesIO((tmp_path / info["path"]).read_bytes())
    if ext == "pdf":
        from pypdf import PdfReader

        assert "正文" in PdfReader(stream).pages[0].extract_text()
    elif ext == "xlsx":
        from openpyxl import load_workbook

        assert load_workbook(stream).active["B2"].data_type == "s"
    else:
        with ZipFile(stream) as package:
            assert package.testzip() is None
            assert "正文".encode() in package.read(
                "word/document.xml" if ext == "docx" else "ppt/slides/slide2.xml"
            )
    with pytest.raises(HarnessExecutionError):
        render_office(ctx, data)
    with pytest.raises(HarnessExecutionError):
        render_office(ctx, data.model_copy(update={"path": "../blocked." + ext}))


def test_v1_manufacturing_upgrade(tmp_path):
    from app.bluejay_manufacturing import MANUFACTURING
    from app.bluejay_presets import stage_bundle

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    stage_bundle(tmp_path, {"xlsx", "docx"})
    (tmp_path / ".bluejay-presets-v1.json").write_text("{}", encoding="utf8")
    with Session(engine) as db:
        db.add(
            AgentProfile(
                id="bluejay-workspace",
                tenant_id="demo",
                name="通用工作区",
                metadata_json={"owner_user_id": "admin"},
            )
        )
        db.add(AgentProfile(id="overall", tenant_id="demo", name="公共", is_overall=True))
        db.commit()
        initialize_presets(db, tmp_path, "demo")
        assert len(MANUFACTURING) == 10
        avatars = set()
        for aid, (_, avatar, _, _, _, _) in MANUFACTURING.items():
            row = db.get(AgentProfile, aid)
            assert row.metadata_json["avatar_preset"] == avatar
            avatars.add(avatar)
        assert len(avatars) == 10
        assert not (tmp_path / "pdf").exists()
        assert db.get(AgentProfile, "bluejay-office-assistant") is None
        row.name = "管理员自定义岗位"
        db.add(row)
        db.commit()
        initialize_presets(db, tmp_path, "demo")
        assert row.name == "管理员自定义岗位"
