"""Rebuild the two RC7 data layouts from synthetic data, never a company volume."""

import secrets
import sqlite3

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.api.auth import LoginRequest, login
from app.bluejay import DifyApp, DifyBinding, dify_inventory
from app.bluejay_catalog import CatalogGrant
from app.bluejay_presets import PRESETS, initialize_presets
from app.db import database
from app.db.models import AgentProfile, ChatSession, Message, Tenant, User
from app.security.auth import hash_password
from app.security.encryption import decrypt_secret, encrypt_secret


def seed_rc7(engine, root, patched, password):
    # Register the old app and catalog tables but not the additions from issue 17.
    SQLModel.metadata.create_all(
        engine,
        tables=[
            t for t in SQLModel.metadata.sorted_tables if t.name not in {"difyapp", "userquota"}
        ],
    )
    original = secrets.token_hex(24)
    with Session(engine) as db:
        db.add(Tenant(id="plant", name="Plant"))
        for uid, dept in [("first", "QA"), ("second", "IT")]:
            db.add(
                User(
                    id=uid,
                    tenant_id="plant",
                    username=uid,
                    department=dept,
                    password_hash=hash_password(
                        password if uid == "first" else secrets.token_urlsafe(32)
                    ),
                )
            )
        db.add(CatalogGrant(tenant="plant", subject="dept:QA", allow=True))
        db.add(
            AgentProfile(
                tenant_id="plant",
                id="bluejay-workspace",
                name="通用工作区",
                metadata_json={"owner_user_id": "first"},
            )
        )
        db.add(AgentProfile(tenant_id="plant", id="overall", name="公共", is_overall=True))
        db.commit()
        initialize_presets(db, root, "plant")
        for aid in ["legacy", "extra", "retired"] if patched else ["legacy"]:
            metadata = {"runtime": "dify", "dify_mode": "Chatflow", "owner_user_id": "first"}
            if patched:
                metadata["hidden_user_ids"] = ["second"]
            db.add(
                AgentProfile(
                    tenant_id="plant",
                    id=aid,
                    name=aid,
                    status="inactive" if aid == "retired" else "active",
                    metadata_json=metadata,
                )
            )
        db.add(
            DifyBinding(
                tenant="plant",
                agent_id="legacy",
                endpoint="https://one.invalid/v1",
                encrypted=encrypt_secret(original),
            )
        )
        db.add(ChatSession(id="history", tenant_id="plant", user_id="first", agent_id="legacy"))
        db.add(Message(tenant_id="plant", session_id="history", role="user", content="历史问题"))
        db.commit()

    if patched:
        # The field shapes below model the issue report, not a production database dump.
        # The management UI updated the endpoint and key after importing the old binding.
        with engine.begin() as conn:
            sql = conn.exec_driver_sql
            sql(
                "CREATE TABLE difyapp (agent_id TEXT PRIMARY KEY, tenant TEXT NOT NULL,"
                " name TEXT NOT NULL, endpoint TEXT NOT NULL, encrypted TEXT NOT NULL,"
                " mode TEXT NOT NULL)"
            )
            sql(
                "CREATE TABLE userquota (tenant_id TEXT, user_id TEXT,"
                " monthly_token_limit INTEGER, updated_at REAL, PRIMARY KEY (tenant_id, user_id))"
            )
            sql("INSERT INTO userquota VALUES ('plant', 'first', 12345, 1)")
            for aid in ("legacy", "extra"):
                sql(
                    "INSERT INTO difyapp VALUES (?, 'plant', ?, ?, ?, 'Chatflow')",
                    (aid, aid, f"https://{aid}.invalid/v1", encrypt_secret(secrets.token_hex(24))),
                )
    return original


def snapshot(engine, patched):
    with Session(engine) as db:
        user = db.get(User, "first")
        assert user.department == "QA"
        assert db.get(CatalogGrant, ("plant", "dept:QA")).allow
        assert db.get(ChatSession, "history").user_id == user.id
        assert (
            db.exec(select(Message).where(Message.session_id == "history")).one().content
            == "历史问题"
        )
        agents = {a.id: a for a in db.exec(select(AgentProfile))}
        assert set(PRESETS) <= agents.keys()
        assert agents["legacy"].metadata_json.get("hidden_user_ids", []) == (
            ["second"] if patched else []
        )
        profiles = {k: (a.name, a.status) for k, a in agents.items()}
        original = decrypt_secret(db.get(DifyBinding, "plant").encrypted)
    if not patched:
        return profiles, original
    assert profiles["retired"][1] == "inactive"
    with engine.connect() as conn:
        quota = conn.exec_driver_sql(
            "SELECT monthly_token_limit FROM userquota WHERE tenant_id='plant' AND user_id='first'"
        ).scalar_one()
        rows = conn.exec_driver_sql(
            "SELECT agent_id, endpoint, encrypted FROM difyapp WHERE tenant='plant' ORDER BY agent_id"
        ).all()
    assert quota == 12345
    assert [r[0] for r in rows] == ["extra", "legacy"]
    return profiles, original, [(aid, url, decrypt_secret(key)) for aid, url, key in rows]


@pytest.mark.parametrize("patched", [False, True], ids=["stock", "issue17"])
def test_rc7_upgrade_reopen_and_restore(tmp_path, monkeypatch, patched):
    path = tmp_path / "rc7.db"
    backup = tmp_path / "pre-upgrade.db"
    engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "database_url", str(engine.url))
    try:
        password = secrets.token_urlsafe(32)
        original = seed_rc7(engine, tmp_path, patched, password)
        expected = snapshot(engine, patched)
        assert expected[1] == original
        with sqlite3.connect(path) as src, sqlite3.connect(backup) as dst:
            src.backup(dst)
        for _ in range(2):
            engine.dispose()
            database.init_db()
            assert snapshot(engine, patched) == expected
            with Session(engine) as db:
                admin = User(id="local", tenant_id="plant", role="admin", username="it")
                inventory = dify_inventory(admin, db)
                assert bool(inventory["migration_issue"]) == patched
                ids = [row["agent_id"] for row in inventory["apps"]]
                assert ids == (["extra", "legacy"] if patched else ["legacy"])
                app = db.get(DifyApp, "legacy")
                assert app.tenant == "plant"
                assert app.encrypted not in str(inventory)
                if patched:
                    assert app.endpoint == "https://legacy.invalid/v1"
                    assert decrypt_secret(app.encrypted) != original
                else:
                    assert app.endpoint == "https://one.invalid/v1"
                    assert decrypt_secret(app.encrypted) == original
    finally:
        engine.dispose()
    restored = create_engine(f"sqlite:///{backup}")
    try:
        assert snapshot(restored, patched) == expected
        with Session(restored) as db:
            request = LoginRequest(tenant_id="plant", username="first", password=password)
            result = login(request, db=db)
            assert result.token and result.user.id == db.get(ChatSession, "history").user_id
    finally:
        restored.dispose()


def test_inventory_denies_cross_tenant_and_preserves_disabled():
    from fastapi import HTTPException

    from app.bluejay import migrate_legacy_dify

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        for tenant, status in (("a", "inactive"), ("b", "active")):
            db.add(
                AgentProfile(
                    id=tenant,
                    name=tenant,
                    tenant_id=tenant,
                    status=status,
                    metadata_json={"runtime": "dify"},
                )
            )
        key = encrypt_secret(secrets.token_hex(24))
        db.add(DifyBinding(tenant="a", agent_id="a", endpoint="https://a.invalid", encrypted=key))
        db.add(DifyBinding(tenant="c", agent_id="b", endpoint="https://c.invalid", encrypted=key))
        db.add(
            DifyApp(
                tenant="b",
                agent_id="b",
                name="private",
                mode="Chatflow",
                endpoint="https://b.invalid",
                encrypted=key,
            )
        )
        db.commit()
        issues = migrate_legacy_dify(db)
        assert set(issues) == {"a", "c"}
        assert db.get(AgentProfile, "a").status == "inactive"
        assert db.get(DifyApp, "a") is None
        assert db.get(DifyApp, "b").tenant == "b"
        for tenant in issues:
            viewer = User(tenant_id=tenant, username="viewer", role="member")
            with pytest.raises(HTTPException) as exc:
                dify_inventory(viewer, db)
            assert exc.value.status_code == 403
            viewer.role = "admin"
            assert dify_inventory(viewer, db) == {"apps": [], "migration_issue": issues[tenant]}
