import json
from datetime import UTC
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from app.collaboration import artifacts, gateway, workflow
from app.llm.model_protocols import ModelApiProtocol


def config(url):
    return SimpleNamespace(
        base_url=url,
        api_protocol=ModelApiProtocol.OPENAI_CHAT_COMPLETIONS,
        max_output_tokens=500,
        api_key_encrypted="test-reference",
    )


@pytest.mark.parametrize(
    "bad",
    [
        "https://203.0.113.1/v1",
        "https://private.invalid/v1",
        "http://10.1.2.3/v1",
        "http://127.0.0.1@203.0.113.11/v1",
        "https://10.1.2.3/v1?next=test",
        "https://10.1.2.3:0/v1",
        "https://10.1.2.3/%2e%2e/v1",
        "https://10.1.2.3/admin/../v1",
        "https://10.1.2.3/v1#token",
        "https://169.254.169.254/v1",
        "https://[::1]/v1",
    ],
)
def test_reject_untrusted_endpoints_even_if_configured(bad, monkeypatch):
    monkeypatch.setenv("BLUEJAY_COLLABORATION_BASE_URL", bad)
    with pytest.raises(gateway.Blocked):
        gateway.endpoint(config(bad))


def test_endpoint_must_match_and_must_use_text_protocol(monkeypatch):
    url = "https://10.0.0.1:8443/models/v1"
    monkeypatch.setenv("BLUEJAY_COLLABORATION_BASE_URL", url)
    item = config(url)
    assert gateway.endpoint(item) == url + "/chat/completions"
    with pytest.raises(gateway.Blocked):
        gateway.endpoint(config("https://10.0.0.2:8443/models/v1"))
    item.api_protocol = ModelApiProtocol.OPENAI_RESPONSES
    with pytest.raises(gateway.Blocked):
        gateway.endpoint(item)


def test_model_response_contract():
    call = gateway.Call(config(""), [], 500)
    msg = {"role": "assistant", "content": "text"}
    usage = {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}
    choice = {"finish_reason": "stop", "message": msg}

    def read(message=msg, meter=usage, reason="stop"):
        return gateway.unpack(
            {"usage": meter, "choices": [{**choice, "finish_reason": reason, "message": message}]},
            call,
        )

    assert read() == ("text", 20)
    for value in (
        None,
        {},
        {**usage, "total_tokens": 21},
        {**usage, "prompt_tokens": True},
        {**usage, "completion_tokens": -1},
    ):
        with pytest.raises(gateway.Blocked) as exc:
            read(meter=value)
        assert exc.value.code == "usage"
    for message in (
        {**msg, "tool_calls": [{"name": "write"}]},
        {**msg, "function_call": {"name": "write"}},
    ):
        with pytest.raises(gateway.Blocked) as exc:
            read(message)
        assert exc.value.code == "tool_denied" and exc.value.usage == 20
    with pytest.raises(gateway.Blocked) as exc:
        read(reason="length")
    assert exc.value.code == "truncated"
    with pytest.raises(gateway.Blocked) as exc:
        read(meter={"prompt_tokens": 3000, "completion_tokens": 8, "total_tokens": 3008})
    assert exc.value.code == "over_budget"


def test_internal_https_requires_a_trusted_certificate(tmp_path, monkeypatch):
    """A temporary service CA works without disabling server identity verification."""
    import asyncio
    import secrets
    import ssl
    import threading
    from datetime import datetime, timedelta
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from ipaddress import ip_address

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    address = "127.0.0.1"
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Bluejay local test")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address(address))]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    public, private = tmp_path / "server.crt", tmp_path / "server.key"
    password = secrets.token_bytes(32).hex().encode()
    public.write_bytes(certificate.public_bytes(pem))
    private.write_bytes(
        key.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(password)
        )
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(public, private, password)
    secret = secrets.token_urlsafe()
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers.get("Authorization") == "Bearer " + secret))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {"role": "assistant", "content": "ok"},
                            }
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                    }
                ).encode()
            )

    with ThreadingHTTPServer((address, 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"https://{address}:{server.server_port}/v1"
            monkeypatch.setenv("BLUEJAY_COLLABORATION_BASE_URL", url)
            monkeypatch.setattr(gateway, "decrypt_secret", lambda _: secret)
            item = config(url)
            item.model, item.temperature = "test", 0.1
            call = gateway.Call(item, [{"role": "user", "content": "test"}], 80)
            with pytest.raises(gateway.Blocked) as untrusted:
                asyncio.run(gateway.complete(call))
            assert untrusted.value.code == "gateway" and not seen
            monkeypatch.setenv("SSL_CERT_FILE", str(public))
            assert asyncio.run(gateway.complete(call)) == ("ok", 12)
            assert seen == [("/v1/chat/completions", True)]
        finally:
            server.shutdown()
            thread.join(timeout=3)


@pytest.mark.parametrize(
    "change", ["wrong_source", "invented_fact", "additional_worker", "missing_member", "duplicate"]
)
def test_fixed_assignments_require_real_evidence(change):
    body = workflow.Create(mode="writing", goal="汇报", material="仅此一段", request_id="request01")
    plan = {
        "title": "报告",
        "style": "简洁",
        "facts": [{"source": 1, "quote": "仅此"}],
        "sections": [{"heading": str(i), "focus": "分析", "sources": [1]} for i in range(3)],
    }
    if change == "wrong_source":
        plan["sections"][0]["sources"] = [2]
    elif change == "invented_fact":
        plan["facts"][0]["quote"] = "无此事实"
    elif change == "additional_worker":
        plan["sections"][1]["agent"] = "any"
    elif change == "missing_member":
        plan["sections"].pop()
    else:
        plan["sections"][1]["heading"] = "0"
    with pytest.raises(ValueError):
        workflow.validate_output("plan", json.dumps(plan), body, {}, False)


def test_word_input_rejects_active_xml_and_preserves_inert_text():
    unsafe = BytesIO()
    with ZipFile(unsafe, "w") as f:
        f.writestr(
            "word/document.xml",
            '<!DOCTYPE doc [<!ENTITY x "test">]><doc><body><p>&x;</p></body></doc>',
        )
    with pytest.raises(ValueError):
        artifacts.read_material("report.docx", unsafe.getvalue())
    assert artifacts.read_material("text.md", b"\xef\xbb\xbfplain") == "plain"
    assert workflow.fragments("a" * 601 + "\n\nb") == {1: "a" * 600, 2: "a", 3: "b"}
