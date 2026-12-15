import json

import pytest
from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine, select

from app import bluejay_catalog as c
from app.db.models import User

DSL = """kind: app
app: {name: '8D', mode: workflow}
workflow:
  graph:
    nodes:
      - data: {type: start, variables: [{variable: query, required: true}]}
"""


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setenv(
        "BLUEJAY_MANAGED_SERVICES",
        json.dumps(
            {
                "qa": {
                    "tenant": "t",
                    "developers": ["*"],
                    "url": "https://mcp.invalid",
                    "readonly_tools": ["review"],
                    "independent": True,
                }
            }
        ),
    )

    def bridge(p, action, u, **kwargs):
        return {
            "takeover": True,
            "isolated": True,
            "remote": "app1",
            "published": True,
            "tool": "review",
            "risk": "low",
            "token": "synthetic",
        }

    monkeypatch.setattr(c, "bridge", bridge)
    monkeypatch.setattr(
        c, "discover", lambda p, u: [{"name": "review", "input_schema": c.parse_dsl(DSL)[1]}]
    )
    monkeypatch.setattr(c, "execute_mcp_tool", lambda config, args, **kw: args["query"])
    with Session(engine) as db:
        users = [
            User(tenant_id="t", username=n, department="QA", role=r, password_hash="")
            for n, r in [("it", "admin"), ("alice", "member"), ("bob", "member")]
        ]
        db.add_all(users)
        db.commit()
        c.grant(c.Grant(subject="dept:QA", allow=True), users[0], db)
        yield db, *users


def payload():
    return c.Import(
        space="qa",
        request_id="request_1",
        dsl=DSL,
        policy=c.Policy(skill=True, auto=True, confirm=False),
    )


def test_lifecycle(env):
    db, it, a, b = env
    asset = c.create(payload(), a, db)
    assert asset["state"] == "ready" and asset["employee"]
    key = asset["id"]
    assert c.create(payload(), a, db)["id"] == key
    assert c.catalog(b, db)["apps"] == []
    with pytest.raises(HTTPException):
        c.asset(db, b, key)
    assert c.dispatch(db, a, "staff", {"app_id": key, "query": "8D"})["answer"] == "8D"
    c.grant(c.Grant(subject="user:alice", allow=False), it, db)
    assert not c.developer(db, a)
    with pytest.raises(HTTPException):
        c.change(key, c.Policy(), a, db)
    assert c.invoke(key, c.Invocation(inputs={"query": "ok"}), a, db)["answer"] == "ok"
    assert c.dashboard(it, db)["stats"][0]["total"] == 2
    c.change(key, c.Policy(enabled=False), it, db)
    with pytest.raises(HTTPException):
        c.asset(db, a, key)
    assert db.exec(select(c.CatalogAudit)).all()


def test_resume(env, monkeypatch):
    db, it, a, _b = env
    original = c.bridge
    monkeypatch.setattr(c, "bridge", lambda *args, **kw: {"takeover": False})
    with pytest.raises(HTTPException):
        c.create(payload(), a, db)
    monkeypatch.setattr(
        c,
        "bridge",
        lambda *args, **kw: {
            "takeover": True,
            "isolated": True,
            "remote": "app1",
            "published": False,
        },
    )
    row = c.create(payload(), a, db)
    assert row["state"] == "pending"
    monkeypatch.setattr(c, "bridge", original)
    assert c.resume(row["id"], c.Resume(), it, db)["state"] == "ready"


@pytest.mark.parametrize(
    "addition",
    [
        "key: &x [1,2]",
        "url: https://outside.invalid",
        "api_key: private",
        "type: code",
        "key: !!python/object:invalid {}",
    ],
)
def test_reject(addition):
    with pytest.raises(HTTPException):
        c.parse_dsl(DSL + addition)


def test_boundaries(env, monkeypatch):
    db, it, a, b = env
    req = payload()
    req.policy.public = True
    req.policy.audience = ["dept:QA"]
    with pytest.raises(HTTPException):
        c.create(req, a, db)
    key = c.create(req, it, db)["id"]
    assert c.catalog(b, db)["apps"][0]["id"] == key
    with pytest.raises(HTTPException):
        c.invoke(key, c.Invocation(inputs={}), b, db)
    with pytest.raises(HTTPException):
        c.invoke(key, c.Invocation(inputs={"query": "x"}, attachments={"file": "invalid"}), b, db)
    monkeypatch.setattr(c, "bridge", lambda *args, **kw: {"token": "local", "risk": "high"})
    assert c.invoke(key, c.Invocation(inputs={"query": "x"}), a, db)["status"] == "failed"
    monkeypatch.setattr(c, "bridge", lambda *args, **kw: {"token": "local", "risk": "low"})

    def uncertain(*args, **kw):
        raise TimeoutError()

    monkeypatch.setattr(c, "execute_mcp_tool", uncertain)
    run = c.invoke(key, c.Invocation(inputs={"query": "x"}), a, db)
    assert run["status"] == "unknown"
    with pytest.raises(HTTPException):
        c.stop(run["id"], a, db)
    with pytest.raises(HTTPException):
        c.read_run(run["id"], b, db)
    with pytest.raises(HTTPException):
        c.invoke(key, c.Invocation(inputs={"query": "x"}, retry_of=run["id"]), a, db)
    monkeypatch.setattr(c, "bridge", lambda *args, **kw: {"stopped": True})
    assert c.stop(run["id"], a, db)["status"] == "cancelled"


def test_managed_mcp(env):
    db, it, _a, b = env
    req = c.Import(
        space="qa",
        tool="review",
        request_id="tool_req_1",
        policy=c.Policy(employee=False, skill=True),
    )
    row = c.create(req, it, db)
    assert not row["employee"]
    assert c.change(row["id"], c.Policy(), it, db)["employee"]
    assert c.inspect_service(c.Discovery(url="https://mcp.invalid"), it)["tools"][0]["allowed"]
    with pytest.raises(HTTPException):
        c.inspect_service(c.Discovery(url="https://unknown.invalid"), it)
    with pytest.raises(HTTPException):
        c.create(req, b, db)
    req.tool = "other"
    with pytest.raises(HTTPException):
        c.create(req, it, db)


def test_catalog_api(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    _db, _it, _a, _b = env
    api = FastAPI()
    api.include_router(c.router)
    # A separate connection pool prevents SQLite in-memory state crossing test threads.
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        person = User(tenant_id="t", username="admin", role="admin", password_hash="")
        session.add(person)
        session.commit()
        api.dependency_overrides[c.get_session] = lambda: session
        api.dependency_overrides[c.get_current_user] = lambda: person
        client = TestClient(api)
        endpoint = "/api/bluejay/catalog"
        response = client.post(endpoint + "/imports", json=payload().model_dump())
        assert response.status_code == 200
        assert response.json()["state"] == "ready"
        assert "source" not in response.json()
        assert client.get(endpoint + "/admin").status_code == 200
        assert client.get(endpoint).json()["apps"][0]["name"] == "8D"


def test_delivery_by_employee_number(env, tmp_path, monkeypatch):
    from app.bluejay import export_path

    db, it, a, b = env
    monkeypatch.setenv("BLUEJAY_EXPORT_ROOT", str(tmp_path))
    monkeypatch.setenv(
        "BLUEJAY_DELIVERY_MOUNTS", json.dumps({"work": {"tenant": "t", "root": str(tmp_path)}})
    )
    (tmp_path / a.username).mkdir()
    c.configure_delivery(c.MountChoice(name="work"), it, db)
    assert c.delivery_settings(it, db)["name"] == "work"
    target = export_path("t", a.id, "review.txt", db)
    assert target == tmp_path / a.username / "review.txt"
    target.write_text("previous")
    with pytest.raises(ValueError):
        export_path("t", a.id, "review.txt", db)
    with pytest.raises((ValueError, OSError)):
        export_path("t", b.id, "review.txt", db)
    with pytest.raises(ValueError):
        export_path("t", a.id, "../review.txt", db)
    with pytest.raises(HTTPException):
        c.configure_delivery(c.MountChoice(name="invalid"), it, db)
