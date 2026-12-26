import asyncio
import ssl
from datetime import datetime, timedelta, timezone

import pytest

from bluejay_tls import provision


def test_private_trust_renewal_and_rejection(tmp_path):
    host = "office.internal"
    now = datetime.now(timezone.utc)
    initial = provision(tmp_path, host, now)
    root = (tmp_path / "root.crt").read_bytes()
    assert provision(tmp_path, host, now) == initial

    async def handshake():
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(tmp_path / "employee.crt", tmp_path / "employee.key")
        async def respond(reader, writer):
            writer.write(b"ok")
            await writer.drain()
            writer.close()
        async with await asyncio.start_server(respond, "127.0.0.1", 0, ssl=server) as listener:
            addr = listener.sockets[0].getsockname()
            trusted = ssl.create_default_context(cafile=str(tmp_path / "root.crt"))
            reader, writer = await asyncio.open_connection(*addr, ssl=trusted, server_hostname=host)
            assert await reader.read() == b"ok"
            writer.close()
            await writer.wait_closed()
            for ctx, name in ((trusted,"different.internal"), (ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),host)):
                with pytest.raises(ssl.SSLCertVerificationError):
                    await asyncio.open_connection(*addr, ssl=ctx, server_hostname=name)
    asyncio.run(handshake())
    assert provision(tmp_path, host, now + timedelta(days=65)) != initial
    assert (tmp_path / "root.crt").read_bytes() == root
    with pytest.raises(ValueError):
        provision(tmp_path, "other.internal", now + timedelta(days=65))
