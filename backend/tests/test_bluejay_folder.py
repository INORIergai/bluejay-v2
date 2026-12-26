from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import SQLModel, Session, create_engine, select

from app import bluejay  # noqa: F401 - register application tables
from app import bluejay_folder as folder
from app.core.agent_loop import AgentLoop
from app.db.models import AgentProfile, Message, User
from app.session.session_schema import ChatTurnRequest


def test_folder_text_only(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'folder.db'}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(User(id="u", tenant_id="t", username="u", role="member", password_hash="disabled"))
        db.add(AgentProfile(id="a", tenant_id="t", name="editor"))
        db.commit()
        loop = AgentLoop(db)
        monkeypatch.setattr(loop, "_get_request_model", lambda *args: object())
        replies = iter(['{"tool":"read","path":"a.md"}',
                        '{"tool":"write","path":"b.md","content":"result"}'])

        def provider(body):
            assert "tools" not in body
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(replies)))],
                                   usage=SimpleNamespace(total_tokens=15))

        monkeypatch.setattr(folder, "LLMClient", lambda _: SimpleNamespace(
            model="test", temperature=0, max_output_tokens=120,
            _protocol_driver=lambda: SimpleNamespace(complete=provider)))
        request = ChatTurnRequest(tenant_id="t", user_id="u", agent_id="a", local_folder_assistant=True,
                                  message="read file", folder_prompt="read file")
        response = folder.run_folder(loop, request, "folder")
        assert db.exec(select(Message)).all() == []
        request.session_id = response.session_id
        request.message = "private tool observations"
        folder.run_folder(loop, request, "folder")
        assert [m.content for m in db.exec(select(Message))] == ["read file", "result"]
        assert folder.accounts.usage(db, "t", "u")["used_tokens"] == 30
        request.use_computer = True
        with pytest.raises(HTTPException):
            folder.run_folder(loop, request, "folder")
    engine.dispose()
