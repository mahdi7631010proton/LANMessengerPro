"""Device cryptographic identity for LAN Messenger Pro.

Every installation owns a long-lived Ed25519 key pair created on first run:

  * the public key yields a stable, unforgeable device_id;
  * the private key signs discovery datagrams and connection challenges;
  * a self-signed X.509 certificate carrying the same key secures every TCP
    connection with TLS 1.3.

Peers are trusted on first sight (TOFU) and pinned by certificate fingerprint
afterwards, so a later identity change is detected and refused.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import os
import ssl
import threading
from pathlib import Path
from typing import Optional

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.x509.oid import NameOID

    _CRYPTO_OK = True
    _CRYPTO_ERROR = ""
except Exception as exc:  # pragma: no cover - only hit without the dependency
    _CRYPTO_OK = False
    _CRYPTO_ERROR = str(exc)


class IdentityError(RuntimeError):
    """Raised when secure mode is required but cannot be provided."""


def crypto_available() -> bool:
    return _CRYPTO_OK


def _require_crypto() -> None:
    if not _CRYPTO_OK:
        raise IdentityError(
            "the 'cryptography' package is required for secure mode "
            "(run setup.bat to install it): " + _CRYPTO_ERROR
        )


def _restrict_permissions(path: Path) -> None:
    """Best effort: keep the private key readable only by the current user."""
    try:
        if os.name == "nt":
            import subprocess

            user = os.environ.get("USERNAME") or ""
            if user:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r",
                     "/grant:r", "%s:F" % user],
                    capture_output=True, check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        else:
            os.chmod(path, 0o600)
    except Exception:
        pass


def fingerprint_of_der(der: bytes) -> str:
    """Lower-case hex SHA-256 of a certificate in DER form."""
    return hashlib.sha256(der).hexdigest()


def pretty_fingerprint(fingerprint: str) -> str:
    """Group a hex fingerprint into readable blocks for the UI."""
    clean = (fingerprint or "").replace(":", "").strip().lower()
    return " ".join(clean[i:i + 4] for i in range(0, min(len(clean), 32), 4))


def short_code(fingerprint_a: str, fingerprint_b: str) -> str:
    """A 6-digit comparison code derived from two fingerprints (TOFU check)."""
    pair = "".join(sorted([fingerprint_a or "", fingerprint_b or ""]))
    digest = hashlib.sha256(pair.encode("utf-8")).digest()
    value = int.from_bytes(digest[:4], "big") % 1_000_000
    return "%06d" % value


class DeviceIdentity:
    """Loads or creates this machine's Ed25519 key and TLS certificate."""

    def __init__(self, directory: Path) -> None:
        _require_crypto()
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.key_path = self.dir / "device-key.pem"
        self.cert_path = self.dir / "device-cert.pem"
        self._lock = threading.Lock()
        self._private: ed25519.Ed25519PrivateKey
        self._cert: x509.Certificate
        self._cert_der: bytes = b""
        self._fingerprint: str = ""
        self._load_or_create()

    # ------------------------------------------------------------- creation

    def _load_or_create(self) -> None:
        if self.key_path.is_file() and self.cert_path.is_file():
            try:
                self._load()
                return
            except Exception:
                # Corrupt identity: back it up and make a fresh one.
                for path in (self.key_path, self.cert_path):
                    with _suppress():
                        path.replace(path.with_suffix(path.suffix + ".broken"))
        self._create()

    def _load(self) -> None:
        key_pem = self.key_path.read_bytes()
        self._private = serialization.load_pem_private_key(key_pem, password=None)
        if not isinstance(self._private, ed25519.Ed25519PrivateKey):
            raise IdentityError("device key is not Ed25519")
        cert_pem = self.cert_path.read_bytes()
        self._cert = x509.load_pem_x509_certificate(cert_pem)
        self._cert_der = self._cert.public_bytes(serialization.Encoding.DER)
        self._fingerprint = fingerprint_of_der(self._cert_der)

    def _create(self) -> None:
        self._private = ed25519.Ed25519PrivateKey.generate()
        public = self._private.public_key()
        device_id = self._compute_device_id(public)
        now = datetime.datetime.utcnow()
        subject = issuer = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "LANMessengerPro-" + device_id),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "LAN Messenger Pro"),
        ])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(public)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(private_key=self._private, algorithm=None)
        )
        self._cert = cert
        self._cert_der = cert.public_bytes(serialization.Encoding.DER)
        self._fingerprint = fingerprint_of_der(self._cert_der)

        key_pem = self._private.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        tmp_key = self.key_path.with_suffix(".tmp")
        tmp_key.write_bytes(key_pem)
        os.replace(tmp_key, self.key_path)
        _restrict_permissions(self.key_path)

        tmp_cert = self.cert_path.with_suffix(".tmp")
        tmp_cert.write_bytes(self._cert.public_bytes(serialization.Encoding.PEM))
        os.replace(tmp_cert, self.cert_path)

    @staticmethod
    def _compute_device_id(public: "ed25519.Ed25519PublicKey") -> str:
        raw = public.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return hashlib.sha256(raw).hexdigest()[:32]

    # ------------------------------------------------------------- accessors

    @property
    def device_id(self) -> str:
        return self._compute_device_id(self._private.public_key())

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    @property
    def public_raw(self) -> bytes:
        return self._private.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    @property
    def public_b64(self) -> str:
        return base64.b64encode(self.public_raw).decode("ascii")

    # ------------------------------------------------------------- signing

    def sign(self, data: bytes) -> bytes:
        with self._lock:
            return self._private.sign(data)

    def sign_b64(self, data: bytes) -> str:
        return base64.b64encode(self.sign(data)).decode("ascii")

    @staticmethod
    def verify(public_b64: str, data: bytes, signature_b64: str) -> bool:
        """Verify an Ed25519 signature given a base64 public key + signature."""
        if not _CRYPTO_OK:
            return False
        try:
            raw = base64.b64decode(public_b64.encode("ascii"))
            sig = base64.b64decode(signature_b64.encode("ascii"))
            key = ed25519.Ed25519PublicKey.from_public_bytes(raw)
            key.verify(sig, data)
            return True
        except Exception:
            return False

    @staticmethod
    def device_id_for(public_b64: str) -> str:
        """Recompute the device_id that a given public key must map to."""
        raw = base64.b64decode(public_b64.encode("ascii"))
        return hashlib.sha256(raw).hexdigest()[:32]

    # ------------------------------------------------------------- TLS

    def server_context(self) -> ssl.SSLContext:
        """TLS 1.3 server context presenting this device's certificate."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(certfile=str(self.cert_path), keyfile=str(self.key_path))
        ctx.check_hostname = False
        return ctx

    def client_context(self) -> ssl.SSLContext:
        """TLS 1.3 client context; the server cert is pinned by fingerprint."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    @staticmethod
    def peer_fingerprint(ssl_object: Optional[ssl.SSLObject]) -> str:
        """SHA-256 fingerprint of the certificate the peer presented."""
        if ssl_object is None:
            return ""
        try:
            der = ssl_object.getpeercert(binary_form=True)
        except Exception:
            der = None
        return fingerprint_of_der(der) if der else ""


class _suppress:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return True