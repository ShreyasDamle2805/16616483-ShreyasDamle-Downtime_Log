"""Generate a self-signed HTTPS certificate for the local server.

Usage:
    python scripts/make_cert.py [--force]

The certificate and key are written to certs/ (ignored by Git). It includes
localhost, loopback and detected LAN IP addresses as subject alternative names.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parent.parent
CERT_DIR = ROOT / "certs"
CERT_PATH = CERT_DIR / "cert.pem"
KEY_PATH = CERT_DIR / "key.pem"


def _local_ips() -> list[str]:
    ips = {"127.0.0.1", "::1"}
    hostname = socket.gethostname()
    try:
        for info in socket.getaddrinfo(hostname, None):
            addr = info[4][0]
            try:
                ips.add(str(ipaddress.ip_address(addr.split("%")[0])))
            except ValueError:
                pass
    except OSError:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.2)
        try:
            sock.connect(("10.255.255.255", 1))
            ips.add(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        pass
    return sorted(ips)


def generate_certificate(cert_path: Path = CERT_PATH, key_path: Path = KEY_PATH, force: bool = False) -> tuple[Path, Path]:
    if cert_path.exists() and key_path.exists() and not force:
        return cert_path, key_path
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    hostname = socket.gethostname()
    names: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.DNSName(hostname),
    ]
    if "." not in hostname:
        names.append(x509.DNSName(f"{hostname}.local"))
    for ip in _local_ips():
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Unit-2 Downtime Log (local)"),
            x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
        ]
    )
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    try:
        key_path.chmod(0o600)
    except OSError:
        pass
    return cert_path, key_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="replace an existing certificate and key")
    args = parser.parse_args()
    cert, key = generate_certificate(force=args.force)
    print(f"Certificate: {cert}")
    print(f"Private key: {key}")
    print("The browser will warn that the certificate is self-signed; accept it for this local server.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
