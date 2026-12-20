"""Hermetic tests using V2 sessions, access checks, skill bindings and queue boundaries."""

import asyncio
import json
import secrets
from io import BytesIO

import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

from app.api import teams
from app.bluejay_presets import OFFICE, initialize_presets
from app.bluejay_work import board
from app.collaboration import api, gateway, jobs
from app.db.database import get_session
from app.db.models import (
    AgentEvent,
    AgentProfile,
    Message,
    ModelConfig,
    TeamRun,
    TeamTask,
    TeamTaskEvent,
    Tenant,
    User,
)
from app.security.auth import create_access_token
from app.security.encryption import encrypt_secret

URL = "/api/bluejay/collaboration"
BASE = "http://127.0.0.1:19091/v1"
LINES = ["试点线完成首轮验证。", "抽检数量为 80 件。", "复验日期待定。"]
REQUEST = {
    "request_id": "test-case-01",
    "mode": "writing",
    "goal": "编写交付说明",
    "material": "\n".join(LINES),
}
CHANGE = {"request_id": "test-case-02", "section": 2, "instruction": "简化说明"}


def quote(n):
    return {"source": n, "quote": LINES[n - 1]}


class Model:
    def __init__(self):
        self.calls = []
        self.inflight = self.peak = 0
        self.fail = None

    async def __call__(self, call):
        assert [m["role"] for m in call.messages] == ["system", "user"]
        ctx = json.loads(call.messages[1]["content"])
        self.calls.append(ctx)
        if "职责" in ctx:
            step = "plan"
            result = {
                "title": "试点交付报告",
                "style": "简洁",
                "facts": [quote(1)],
                "sections": [
                    {"heading": label, "focus": "核实", "sources": [i]}
                    for i, label in enumerate(("背景", "抽检", "下一步"), 1)
                ],
            }
        elif "本节" in ctx:
            (i,) = ctx["本节"]["sources"]
            step = f"part{i}"
            assert ctx["原文"] == {str(i): LINES[i - 1]}
            assert "分稿" not in ctx
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            await asyncio.sleep(0.08 if i == 1 else 0.002)
            self.inflight -= 1
            result = {
                "body": ("已改" if "原稿" in ctx else "草稿") + LINES[i - 1],
                "citations": [quote(i)],
                "gaps": [],
            }
        elif "分稿" in ctx:
            step = "edit"
            result = {
                "summary": "待确认复验日期。",
                "bodies": ["编校后" + line for line in LINES]
                if ctx["类型"] == "蜂群写作" and "已改" not in str(ctx)
                else [],
            }
        else:
            step = "review"
            assert "正文" in ctx and len(ctx["原文"]) == 3
            result = {"passed": True, "issues": []}
        if self.fail:
            self.fail(step, result)
        return json.dumps(result, ensure_ascii=False), 123


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite:///" + (tmp_path / "test.sqlite").as_posix(),
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    monkeypatch.setenv("BLUEJAY_COLLABORATION_BASE_URL", BASE)
    monkeypatch.delenv("BLUEJAY_COLLABORATION_TOKENS", raising=False)
    model = Model()
    monkeypatch.setattr(gateway, "complete", model)
    pending = []

    def enqueue(name, func, *args):
        pending.append(lambda: func(*args))

    monkeypatch.setattr(jobs, "enqueue_async_job", enqueue)

    def connect():
        with Session(engine) as db:
            yield db

    app = FastAPI()
    app.include_router(api.router)
    app.include_router(teams.router)
    app.include_router(teams.threads_router)
    app.dependency_overrides[get_session] = connect
    with Session(engine) as db:
        for tenant in ("t", "other"):
            db.add(Tenant(id=tenant, name=tenant))
        users = [
            User(
                id=uid,
                tenant_id="other" if uid == "eve" else "t",
                username=uid,
                password_hash="",
                role="admin" if uid == "bob" else "member",
                department="QA",
            )
            for uid in ("alice", "bob", "eve")
        ]
        db.add_all(users)
        db.add(
            AgentProfile(
                id="bluejay-workspace",
                tenant_id="t",
                name="工作区",
                metadata_json={"owner_user_id": "bob"},
            )
        )
        db.add(AgentProfile(id="overall", tenant_id="t", name="公共", is_overall=True))
        db.add(
            ModelConfig(
                tenant_id="t",
                name="内部测试",
                model="test-model",
                base_url=BASE,
                api_key_encrypted=encrypt_secret(secrets.token_urlsafe()),
                is_default=True,
            )
        )
        db.commit()
        initialize_presets(db, tmp_path, "t")
        tokens = {u.id: {"Authorization": "Bearer " + create_access_token(u)} for u in users}
    with TestClient(app) as client:
        client.headers.update(tokens["alice"])
        yield client, engine, pending, model, tokens
    engine.dispose()


def submit(env, **kw):
    client, _, pending, _, _ = env
    created = client.post(URL, json={**REQUEST, **kw})
    assert created.status_code == 202, created.text
    key = created.json()["id"]
    pending.pop(0)()
    result = client.get(URL + "/" + key)
    assert result.status_code == 200, result.text
    return result.json()


def test_writing_and_revision(env):
    client, engine, pending, model, _ = env
    result = submit(env)
    assert result["status"] == "completed", result
    assert result["verdict"] == "checked"
    assert len(model.calls) == 6 and model.peak == 2
    assert [s["tokens"] for s in result["steps"]] == [123] * 6
    doc = result["document"]
    assert [s["body"] for s in doc["sections"]] == ["编校后" + x for x in LINES]
    url = URL + "/" + result["id"]
    file = client.get(url + "/export/docx")
    assert file.status_code == 200 and file.headers["cache-control"] == "no-store"
    paragraphs = [p.text for p in Document(BytesIO(file.content)).paragraphs]
    assert doc["title"] in paragraphs and "编校后" + LINES[0] in paragraphs
    assert client.get(url + "/export/md").text.startswith("# 试点交付报告")
    with Session(engine) as db:
        assert len(db.exec(select(TeamRun)).all()) == 1
        assert len(db.exec(select(TeamTask)).all()) == 7
        assert len(db.exec(select(Message)).all()) == 2
        for table in (TeamTaskEvent, AgentEvent, TeamTask):
            assert not any("抽检数量" in str(row.model_dump()) for row in db.exec(select(table)))
        rows = board(db.get(User, "alice"), db)
        assert rows[0]["kind"] == "智能协作" and rows[0]["tokens"] == 738
    revision = client.post(url + "/revise", json=CHANGE)
    assert revision.status_code == 202, revision.text
    pending.pop()()
    changed = client.get(URL + "/" + revision.json()["id"]).json()
    assert changed["status"] == "completed" and len(model.calls) == 9
    assert changed["source"] == result["id"]
    assert [s["body"] for s in changed["document"]["sections"]] == [
        "编校后" + LINES[0],
        "已改" + LINES[1],
        "编校后" + LINES[2],
    ]
    assert model.calls[6]["原稿"] == "编校后" + LINES[1]
    assert client.get(url).json()["document"] == doc


@pytest.mark.parametrize("mode", ["supply", "decision", "sfdx"])
def test_teams_preserve_independent_findings(env, mode):
    result = submit(env, mode=mode)
    assert result["status"] == "completed"
    assert [s["body"] for s in result["document"]["sections"]] == ["草稿" + line for line in LINES]
    people = {s["agent"] for s in result["steps"][1:4]}
    if mode == "supply":
        assert people == {
            "bluejay-sqe-supplier-quality",
            "bluejay-supply-risk-monitor",
            "bluejay-pmc-scheduler",
        }
    else:
        assert people == {OFFICE}
    if mode == "sfdx":
        assert "未查重" in result["document"]["notice"]
    assert env[0].post(URL + "/" + result["id"] + "/revise", json=CHANGE).status_code == 409


def test_ownership_including_shared_team_routes(env):
    client, engine, _, _, tokens = env
    result = submit(env)
    url = URL + "/" + result["id"]
    with Session(engine) as db:
        team = db.get(TeamTask, result["id"]).team_id
    for actor in ("bob", "eve"):
        headers = tokens[actor]
        assert client.get(URL, headers=headers).json()["jobs"] == []
        for path in ("", "/export/docx", "/export/md"):
            assert client.get(url + path, headers=headers).status_code == 404
        assert client.post(url + "/revise", headers=headers, json=CHANGE).status_code == 404
        assert client.post(url + "/stop", headers=headers).status_code == 404
    for actor in ("alice", "bob"):
        headers = tokens[actor]
        for path in ("teams", "team-threads"):
            answer = client.get(f"/api/enterprise/{path}?tenant_id=t", headers=headers)
            assert answer.status_code == 200 and answer.json() == []
        for path in ("", "/export", "/events", "/tasks", "/tasks/" + result["id"]):
            answer = client.get(f"/api/enterprise/teams/{team}{path}?tenant_id=t", headers=headers)
            assert answer.status_code == 404, (path, answer.text[:300])
    with Session(engine) as db:
        user = db.get(User, "alice")
        user.department = "New"
        db.add(user)
        db.commit()
    assert client.get(url).status_code == 403


def test_disabled_and_staff_revocation(env, monkeypatch):
    client, engine, pending, model, _ = env
    monkeypatch.delenv("BLUEJAY_COLLABORATION_BASE_URL")
    assert not client.get(URL).json()["enabled"]
    assert client.post(URL, json=REQUEST).status_code == 403
    monkeypatch.setenv("BLUEJAY_COLLABORATION_BASE_URL", BASE)
    created = client.post(URL, json={**REQUEST, "mode": "supply"}).json()
    with Session(engine) as db:
        agent = db.get(AgentProfile, "bluejay-pmc-scheduler")
        agent.status = "deleted"
        db.add(agent)
        db.commit()
    pending.pop()()
    assert not model.calls
    assert client.get(URL + "/" + created["id"]).status_code == 403
    assert client.get(URL).json()["jobs"][0]["code"] == "staff"
    assert (
        client.post(URL, json={**REQUEST, "mode": "supply", "request_id": "other-key"}).status_code
        == 403
    )


def test_duplicate_submission_recovery_and_stop(env):
    client, engine, pending, model, _ = env
    result = client.post(URL, json=REQUEST).json()
    url = URL + "/" + result["id"]
    assert client.post(URL, json=REQUEST).json() == result
    assert client.post(URL, json={**REQUEST, "goal": "新目标"}).status_code == 409
    assert client.post(URL, json={**REQUEST, "request_id": "another-key"}).status_code == 409
    assert len(pending) == 1
    assert client.post(url + "/stop").json()["status"] == "cancelled"
    pending.pop()()
    assert client.post(url + "/stop").json()["status"] == "cancelled"
    assert client.get(url + "/export/docx").status_code == 409
    again = client.post(URL, json={**REQUEST, "request_id": "another-key"}).json()
    with Session(engine) as db:
        jobs.recover(db)
        jobs.recover(db)
    pending.pop()()
    assert not model.calls
    recovered = client.get(URL + "/" + again["id"]).json()
    assert recovered["status"] == "failed" and recovered["code"] == "interrupted"
    assert [s["status"] for s in recovered["steps"]] == ["skipped"] * 6


def test_hard_budget_and_step_limits(env, monkeypatch):
    monkeypatch.setenv("BLUEJAY_COLLABORATION_TOKENS", "1")
    result = submit(env)
    assert not env[3].calls
    assert result["status"] == "failed" and result["code"] == "budget"
    assert result["steps"][0]["status"] == "failed"


@pytest.mark.parametrize("invalid", ["citation", "shape", "tool", "error"])
def test_failed_call_never_promotes_a_draft(env, invalid):
    client, engine, _, model, _ = env

    def fail(step, data):
        if invalid == "citation" and step == "part2":
            data["citations"] = [quote(1)]
        elif invalid == "shape" and step == "edit":
            data["bodies"] = []
        elif invalid == "tool" and step == "review":
            raise gateway.Blocked("tool_denied", "拒绝", 87)
        elif invalid == "error" and step == "edit":
            raise RuntimeError("sensitive-value")

    model.fail = fail
    result = submit(env)
    assert result["status"] == "failed" and result["document"]["verdict"] == "incomplete"
    assert "sensitive-value" not in str(result)
    assert not any(s["status"] in jobs.ACTIVE for s in result["steps"])
    if invalid != "citation":
        draft = client.get(URL + "/" + result["id"] + "/export/md")
        assert draft.status_code == 200 and "未完成复核" in draft.text
    if invalid == "tool":
        assert result["steps"][-1]["tokens"] == 87
    with Session(engine) as db:
        events = db.exec(select(TeamTaskEvent)).all()
        assert any(e.event_type == "collaboration_failed" for e in events)
        assert all("sensitive-value" not in str(e) for e in events)
        assert not db.exec(select(Message).where(Message.role == "assistant")).all()


def test_unverified_number_overrides_positive_model_review(env):
    def fail(step, result):
        if step == "edit":
            result["bodies"][1] = "抽检数量为 999 件。"

    env[3].fail = fail
    result = submit(env)
    assert result["verdict"] == "attention"
    assert "999" in result["document"]["issues"][0]
    assert "待核对" in env[0].get(URL + "/" + result["id"] + "/export/md").text


def test_review_findings_and_resubmit_preserve_history(env):
    def fail(step, result):
        if step == "review":
            result.update(passed=False, issues=["缺少复验签字"])

    env[3].fail = fail
    result = submit(env)
    assert result["status"] == "completed" and result["verdict"] == "attention"
    assert env[0].post(URL, json=REQUEST).json()["status"] == "completed"
    assert not env[2]
    assert result["document"]["issues"] == ["缺少复验签字"]


def test_material_parsing_is_in_memory_and_bounded(env):
    client = env[0]

    def read(name, value):
        return client.post(URL + "/material", files={"file": (name, value)})

    assert read("memo.md", "备忘".encode()).json()["text"] == "备忘"
    for filename, value in [
        ("bad.docx", b"bad"),
        ("bad.doc", b"no"),
        ("bad.txt", b"\x00"),
        ("large.md", b"x" * 12001),
        ("many.md", b"x\n" * 121),
    ]:
        assert read(filename, value).status_code == 422
    doc = Document()
    doc.add_paragraph("标题")
    row = doc.add_table(rows=1, cols=2).rows[0]
    row.cells[0].text = "数量"
    row.cells[1].text = "80"
    buf = BytesIO()
    doc.save(buf)
    assert read("input.docx", buf.getvalue()).json()["text"] == "标题\n数量 | 80"
    for key in ("tenant_id", "owner", "agent", "tool", "model", "step"):
        assert client.post(URL, json={**REQUEST, key: "x"}).status_code == 422


def test_two_simultaneous_requests_can_only_start_one_job(env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    client, _, queue, _, _ = env
    start = Barrier(2)

    def submit_now(n):
        start.wait(timeout=5)
        return client.post(URL, json={**REQUEST, "request_id": f"parallel-{n}"}).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(submit_now, (1, 2))) == [202, 409]
    assert len(queue) == 1
    assert len(client.get(URL).json()["jobs"]) == 1


def test_stop_during_http_keeps_earlier_results_and_never_publishes(env, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    client, engine, pending, model, _ = env
    started = Event()
    aborted = Event()

    async def controlled(call):
        if "分稿" in json.loads(call.messages[1]["content"]):
            started.set()
            try:
                await asyncio.sleep(15)
            except asyncio.CancelledError:
                aborted.set()
                raise
        return await model(call)

    monkeypatch.setattr(gateway, "complete", controlled)
    created = client.post(URL, json=REQUEST).json()
    url = URL + "/" + created["id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(pending.pop())
        assert started.wait(timeout=10)
        assert client.post(url + "/stop").json()["status"] == "cancelled"
        running.result(timeout=4)
    assert aborted.is_set()
    assert client.get(url).json()["status"] == "cancelled"
    assert "未完成复核" in client.get(url + "/export/md").text
    with Session(engine) as db:
        assert len(db.exec(select(Message)).all()) == 1
        assert db.exec(select(TeamRun)).one().final_message_id is None
        assert (
            len(
                db.exec(
                    select(AgentEvent).where(AgentEvent.event_type == "llm_call_finished")
                ).all()
            )
            == 5
        )


def test_revoke_model_while_waiting_for_response(env):
    _, engine, _, model, _ = env

    def revoke(step, _result):
        if step == "plan":
            with Session(engine) as db:
                config = db.exec(select(ModelConfig)).one()
                config.enabled = False
                db.add(config)
                db.commit()

    model.fail = revoke
    result = submit(env)
    assert len(model.calls) == 1
    assert result["code"] == "model"
    assert result["steps"][0]["tokens"] == 123
    assert not result["document"]["facts"]


def test_revision_never_overwrites_original_when_editor_fails(env):
    client, _, pending, model, _ = env
    original = submit(env)
    url = URL + "/" + original["id"]

    def overwrite(step, data):
        if step == "edit":
            data["bodies"] = ["违规覆盖"] * 3

    model.fail = overwrite
    second = client.post(url + "/revise", json=CHANGE).json()
    pending.pop()()
    failure = client.get(URL + "/" + second["id"]).json()
    assert failure["status"] == "failed" and failure["verdict"] == "incomplete"
    assert "违规覆盖" not in str(failure)
    assert client.get(url).json() == original


def test_unresolved_gaps_cannot_appear_fully_checked(env):
    def gap(step, data):
        if step == "part1":
            data["gaps"] = ["负责人待定"]
        if step == "edit":
            data["bodies"][1] = "抽检数量为 80 万元。"

    env[3].fail = gap
    result = submit(env)
    assert result["verdict"] == "attention"
    assert "80万元" in str(result["document"]["issues"])
    assert "待核事项" in str(result["document"]["issues"])


def test_configured_budget_is_checked_for_parallel_reservations(env, monkeypatch):
    # The sum of actual usage is small. A second concurrent reservation must still fit.
    monkeypatch.setenv("BLUEJAY_COLLABORATION_TOKENS", "5700")
    result = submit(env)
    assert result["code"] == "budget"
    assert 1 <= len(env[3].calls) <= 2
    assert all(s["status"] not in jobs.ACTIVE for s in result["steps"])
