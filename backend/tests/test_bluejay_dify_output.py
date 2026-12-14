from app import bluejay


def test_workflow_files_are_ticketed_without_exposing_locations(monkeypatch):
    monkeypatch.setattr(bluejay, "seal", lambda scope, kind, value: (scope, kind, value))
    extra = {}
    file = {
        "dify_model_identity": "__dify__file__",
        "filename": "report.txt",
        "url": "/files/signed",
        "remote_url": "/files/remote",
        "related_id": "private",
    }
    result = {"report": [file], "summary": "done", "link": {"url": "ordinary"}}
    expected = {
        "report": [{"filename": "report.txt"}],
        "summary": "done",
        "link": {"url": "ordinary"},
    }
    assert bluejay._workflow_output(result, "user", extra) == expected
    assert extra == {"files": [("user", "download", "/files/signed")]}
    assert bluejay._workflow_output(result, "user", None) == expected
