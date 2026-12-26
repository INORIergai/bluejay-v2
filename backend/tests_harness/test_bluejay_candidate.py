"""Contracts shared by the RC7 and candidate bridge, with no live service dependency."""

import json
from queue import Queue
from types import SimpleNamespace

import pytest

from app.core.agent_loop import AgentLoop  # noqa: F401  # initialize shared app modules first
from staffdeck_harness.bridge.engine_exec import engine_environment
from staffdeck_harness.bridge.session_runner import (
    next_notification,
    normalize_tool_result,
    rejected_submission,
)
from staffdeck_harness.bridge.worker import (
    HarnessV3WorkerConfig,
    candidate_config,
    render_minimal_patch,
)
from staffdeck_harness.contracts.errors import EngineUnavailable
from staffdeck_harness.events.relay import relay_event


def test_worker_cannot_inherit_server_credentials():
    source = {
        "DSH_HOME": "/tmp/test",
        "STAFFDECK_ACTIVATION_TOKEN": "one-turn",
        "STAFFDECK_MODEL_NAME": "fake",
        "STAFFDECK_MODEL_BASE_URL": "http://127.0.0.1:1234/v1",
        "STAFFDECK_MODEL_API_KEY": "provider-secret",
        "APP_SECRET": "server-secret",
        "NODE_OPTIONS": "untrusted",
        "HTTPS_PROXY": "untrusted",
    }
    env = engine_environment(source)
    assert env["STAFFDECK_MODEL_API_KEY"] == "one-turn"
    assert env["DSH_TELEMETRY_DISABLED"] == "1"
    assert not {"APP_SECRET", "NODE_OPTIONS", "HTTPS_PROXY"} & env.keys()
    assert "secret" not in str(env)


def test_candidate_pin_home_and_loopback(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.platform", "linux")
    config = HarnessV3WorkerConfig(
        tmp_path, tmp_path / "old", model_base_url="http://127.0.0.1:1234/v1"
    )
    url = "http://127.0.0.1:1234/mcp"
    for root in (tmp_path, tmp_path / "apps/cli"):
        root.mkdir(parents=True, exist_ok=True)
        (root / "package.json").write_text(json.dumps({"version": "0.3.0-rc.5"}))
    selected = candidate_config(config, url, "one-turn")
    assert selected.profile == "sdk-minimal"
    assert selected.harness_v3_home != config.harness_v3_home
    overlay = render_minimal_patch(url)
    assert "one-turn" not in overlay
    for name in ("tool-fs", "persistent-bash", "persistent-pwsh", "llm-deepseek"):
        assert f"- id: {name}\n  disabled: true" in overlay
    for bad in (url + "?key=bad", url.replace("1234", "1235"), url.replace("127.0.0.1", "other")):
        with pytest.raises(EngineUnavailable):
            candidate_config(config, bad, "one-turn")
    (tmp_path / "package.json").write_text('{"version":"0.1.2-alpha.2"}')
    with pytest.raises(EngineUnavailable):
        candidate_config(config, url, "one-turn")


def test_result_shape_and_failure_are_preserved():
    message = {"role": "tool", "toolCallId": "example", "content": [], "isError": True}
    error = {"code": "UNKNOWN_TOOL", "message": "unknown"}
    event = {"type": "tool/result", "data": {"message": message, "error": error}}
    normalized = normalize_tool_result(event)
    assert normalize_tool_result(normalized) is normalized
    assert not message["content"]
    (result,) = relay_event(normalized)
    assert result[1]["call_id"] == "example"
    assert result[1]["error"]["code"] == "UNKNOWN_TOOL"


def test_only_typed_rejection_can_initiate_submission_repair():
    text = 'Tool call "mcp__staffdeck__submit_step_result": bad\n\nReceived arguments:\n{bad}'
    error = {"code": "INVALID_TOOL_ARGUMENTS", "message": text}
    event = {"type": "turn/end", "data": {"reason": {"kind": "error", "error": error}}}
    assert rejected_submission([event]) == "{bad}"
    assert rejected_submission([{**event, "type": "assistant/message"}]) is None
    error["code"] = "TIMEOUT"
    assert rejected_submission([event]) is None


def test_queue_closure_is_not_a_poll_timeout():
    sub = SimpleNamespace(_notifications=Queue())
    assert next_notification(sub, timeout=0) is None
    sub._notifications.put(EOFError())
    with pytest.raises(EOFError):
        next_notification(sub)


def test_message_projection_excludes_private_blocks():
    def project(blocks):
        return [
            p["content"]
            for kind, p in relay_event(
                {
                    "type": "assistant/message",
                    "data": {"message": {"content": blocks}, "stream": {}},
                }
            )
            if kind == "model_text_delta"
        ]

    text = {"type": "text", "text": "reply"}
    assert project([{"type": "reasoning", "text": "internal"}, text]) == ["reply"]
    assert not project([text, {"type": "tool-call", "arguments": "private"}])
