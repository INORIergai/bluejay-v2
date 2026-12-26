"""Optional employee TLS listener. Run separately with its own private volume."""
import asyncio
import contextlib
import hashlib
import os
import re
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def pair(directory, name, host, now, issuer=None):
    keyfile, certfile = directory / (name + ".key"), directory / (name + ".crt")
    if keyfile.exists() or certfile.exists():
        key = ser.load_pem_private_key(keyfile.read_bytes(), None)
        cert = x509.load_pem_x509_certificate(certfile.read_bytes())
        if cert.public_key() != key.public_key() or cert.not_valid_before_utc > now:
            raise ValueError("Certificate key or clock mismatch")
        if issuer is None:
            if cert.not_valid_after_utc <= now + timedelta(days=100):
                raise ValueError("Rotate the internal trust anchor before expiry")
            return key, cert
        cert.verify_directly_issued_by(issuer[1])
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if names.get_values_for_type(x509.DNSName) != [host]:
            raise ValueError("Hostname changed. Provision a separate TLS volume")
        if cert.not_valid_after_utc > now + timedelta(days=30):
            return key, cert
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        with keyfile.open("xb") as writer:
            writer.write(key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    ca = issuer is None
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Bluejay " + host if ca else host)])
    builder = (x509.CertificateBuilder().subject_name(subject)
               .issuer_name(subject if ca else issuer[1].subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
               .not_valid_after(now + timedelta(days=1825 if ca else 90))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True)
               .add_extension(x509.KeyUsage(True, False, False, False, False, ca, ca, False, False), critical=True))
    if not ca:
        builder = (builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
                   .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False))
    cert = builder.sign(key if ca else issuer[0], hashes.SHA256())
    temp = certfile.with_suffix(".new")
    temp.write_bytes(cert.public_bytes(ser.Encoding.PEM))
    temp.replace(certfile)
    return key, cert


def provision(directory, host, now=None):
    if len(host) > 55 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s)
                                 for s in host.split(".")) or host.split(".")[-1].isdigit():
        raise ValueError("Use a single internal DNS name")
    now = now or datetime.now(timezone.utc)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = pair(directory, "root", host, now)
    _, cert = pair(directory, "employee", host, now, root)
    return cert.serial_number


async def forward(reader, writer):
    while chunk := await asyncio.wait_for(reader.read(65536), timeout=900):
        writer.write(chunk)
        await writer.drain()


async def accept(reader, writer):
    remote = None
    tasks = []
    try:
        upstream, remote = await asyncio.wait_for(asyncio.open_connection("bluejay", 8787), timeout=10)
        tasks = [asyncio.create_task(forward(reader, remote)), asyncio.create_task(forward(upstream, writer))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (OSError, TimeoutError):
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for conn in (writer, remote):
            if conn:
                conn.close()
                with contextlib.suppress(OSError, TimeoutError):
                    await asyncio.wait_for(conn.wait_closed(), timeout=5)


async def main():
    os.umask(0o077)
    host = os.environ["BLUEJAY_TLS_HOST"].lower()
    directory = Path("/data/tls")
    serial = provision(directory, host)
    print("Bluejay root.crt SHA256", hashlib.sha256((directory / "root.crt").read_bytes()).hexdigest(), flush=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(directory / "employee.crt", directory / "employee.key")
    ctx.set_servername_callback(lambda sock, name, context:
                                None if name == host else ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME)
    async with await asyncio.start_server(accept, "0.0.0.0", 8443, ssl=ctx, ssl_handshake_timeout=8):
        while True:
            await asyncio.sleep(86400)
            updated = provision(directory, host)
            if updated != serial:
                ctx.load_cert_chain(directory / "employee.crt", directory / "employee.key")
                serial = updated


if __name__ == "__main__":
    asyncio.run(main())
