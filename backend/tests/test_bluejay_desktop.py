from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlmodel import Session, create_engine, select

from app.bluejay_desktop import (
    DesktopSnapshot,
    Snapshot,
    list_snapshots,
    read_snapshot,
    save_snapshot,
)
from app.db.models import User


def test_snapshot_isolation_and_encryption():
    engine = create_engine("sqlite://")
    DesktopSnapshot.__table__.create(engine)
    alice = User(id="a", tenant_id="t", username="Alice", password_hash="")
    item = Snapshot(
        id=uuid4(), title="修改", base="0" * 40, target="dev", state="开发中", patch="internal data"
    )
    with Session(engine) as db:
        save_snapshot(item, alice, db)
        stored = db.exec(select(DesktopSnapshot)).one()
        assert "internal data" not in stored.payload
        assert read_snapshot(item.id, alice, db) == item
        for other in [
            alice.model_copy(update={"id": "b"}),
            alice.model_copy(update={"tenant_id": "other"}),
        ]:
            assert not list_snapshots(other, db)
            with pytest.raises(HTTPException) as exc:
                read_snapshot(item.id, other, db)
            assert exc.value.status_code == 404
        item.title = "新标题"
        save_snapshot(item, alice, db)
        rows = list_snapshots(alice, db)
        assert len(rows) == 1 and rows[0]["title"] == item.title and "patch" not in rows[0]


@pytest.mark.parametrize(
    "bad",
    [{"base": "--help"}, {"patch": "x" * 500001}, {"owner": "a"}, {"root": "C:/"}],
    ids=["hash", "limit", "identity", "local-path"],
)
def test_reject_invalid_snapshot(bad):
    valid = {
        "id": uuid4(),
        "title": "test",
        "base": "a" * 40,
        "target": "dev",
        "state": "开发中",
        "patch": "",
    }
    with pytest.raises(ValidationError):
        Snapshot.model_validate({**valid, **bad})
