import secrets
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine, select

from app import bluejay_accounts as ac
from app.bluejay_governance import Batch, Employee, provision
from app.db.models import AgentEvent, AgentProfile, ChatSession, User
from app.security.auth import verify_password


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'accounts.db'}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        for uid, tenant, role in [
            ("admin", "t", "admin"),
            ("u", "t", "member"),
            ("x", "other", "member"),
        ]:
            db.add(User(id=uid, username=uid, tenant_id=tenant, role=role, password_hash="test"))
        db.add(
            AgentProfile(
                id="a", tenant_id="t", name="review", metadata_json={"hidden_user_ids": ["other"]}
            )
        )
        db.add(ChatSession(id="s", tenant_id="t", user_id="u", agent_id="a"))
        db.commit()
        yield db
    engine.dispose()


def test_admin_visibility_and_password(db):
    admin = db.get(User, "admin")
    user = db.get(User, "u")
    for uid, actor in [("x", admin), ("u", user)]:
        with pytest.raises(HTTPException):
            ac.permissions(uid, actor, db)
    for ids in [["a"], []]:
        ac.visibility("u", ac.Visibility(hidden_agent_ids=ids), admin, db)
        assert ac.permissions("u", admin, db)["hidden_agent_ids"] == ids
        assert ac.allowed_agent(db, "t", "u", "a") == (not ids)
        assert not ac.allowed_agent(db, "t", "other", "a")
        if ids:
            with pytest.raises(HTTPException):
                ac.reserve("t", "u", "dify", "a", bind=db.get_bind())
    password = secrets.token_urlsafe(24)
    ac.reset("u", ac.Reset(password=password), admin, db)
    assert verify_password(password, db.get(User, "u").password_hash)


def test_month_and_duplicate(db):
    for stamp in [datetime(2026, 12, 31, 23, 59)] * 2 + [datetime(2027, 1, 1)]:
        db.add(
            AgentEvent(
                session_id="s",
                tenant_id="t",
                event_type="llm_call_finished",
                payload_json={"total_tokens": 15, "call_id": "1"},
                created_at=stamp,
            )
        )
    db.commit()
    for month in [datetime(2026, 12, 1), datetime(2027, 1, 1)]:
        assert ac.usage(db, "t", "u", month)["used_tokens"] == 15


def test_reservation_and_reconciliation(db):
    admin = db.get(User, "admin")
    bind = db.get_bind()

    def run(uid="u"):
        return ac.reserve("t", uid, "harness", "a", bind=bind)

    ac.quota("u", ac.Limit(monthly_token_limit=10), admin, db)
    key = run()
    with pytest.raises(HTTPException) as error:
        run()
    assert error.value.status_code == 429
    ac.settle(key, {"total_tokens": 6}, bind=bind)
    ac.settle(key, {"total_tokens": 100}, bind=bind)
    second = run()
    ac.settle(second, None, bind=bind)
    with pytest.raises(HTTPException):
        run()
    result = ac.permissions("u", admin, db)
    assert (result["used_tokens"], result["running_calls"], result["unknown_calls"]) == (6, 0, 1)
    correction = ac.Correction(reference=result["pending"][0]["reference"], tokens=4)
    ac.reconcile("u", correction, admin, db)
    with pytest.raises(HTTPException):
        ac.reconcile("u", correction, admin, db)
    assert ac.permissions("u", admin, db)["used_tokens"] == 10
    with pytest.raises(HTTPException):
        run()
    ac.quota("u", ac.Limit(monthly_token_limit=0), admin, db)
    ac.quota("admin", ac.Limit(monthly_token_limit=1), admin, db)
    for uid in ["admin", "u"]:
        ac.settle(run(uid), {"total_tokens": 100}, bind=bind)
        ac.settle(run(uid), {"total_tokens": 1}, bind=bind)


def test_backfill_11000(db):
    admin = db.get(User, "admin")
    batch = Batch(
        employees=[
            Employee(username=f"E{i}", department="QA", display_name="Test") for i in range(11000)
        ],
        departments_only=True,
    )
    db.add_all(
        [
            User(
                tenant_id="t",
                username=e.username,
                password_hash="unchanged",
                role="admin" if i == 0 else "member",
            )
            for i, e in enumerate(batch.employees)
        ]
    )
    db.commit()
    assert len(provision(batch, admin, db)["updated"]) == 11000
    batch.confirm = True
    assert len(provision(batch, admin, db)["updated"]) == 11000
    assert len(provision(batch, admin, db)["skipped"]) == 11000
    row = db.exec(select(User).where(User.username == "E0")).one()
    assert (row.department, row.password_hash, row.role) == ("QA", "unchanged", "admin")
