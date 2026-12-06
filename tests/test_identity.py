"""Device identity: stable ids, real signatures, TLS 1.3 contexts."""

from __future__ import annotations

import ssl

import pytest

from softrose.net.identity import (DeviceIdentity, crypto_available,
                                   pretty_fingerprint, short_code)

pytestmark = pytest.mark.skipif(not crypto_available(), reason="cryptography is not installed")


def test_identity_is_created_and_reused(tmp_path):
    first = DeviceIdentity(tmp_path / "identity")
    assert (tmp_path / "identity" / "device-key.pem").is_file()
    assert (tmp_path / "identity" / "device-cert.pem").is_file()
    second = DeviceIdentity(tmp_path / "identity")
    assert first.device_id == second.device_id
    assert first.fingerprint == second.fingerprint


def test_fingerprint_and_id_shapes(tmp_path):
    identity = DeviceIdentity(tmp_path / "identity")
    assert len(identity.fingerprint) == 64
    int(identity.fingerprint, 16)  # must be hex
    assert len(identity.device_id) == 32


def test_two_devices_differ(tmp_path):
    a = DeviceIdentity(tmp_path / "a")
    b = DeviceIdentity(tmp_path / "b")
    assert a.device_id != b.device_id
    assert a.fingerprint != b.fingerprint


def test_sign_and_verify(tmp_path):
    identity = DeviceIdentity(tmp_path / "identity")
    payload = b'{"n":"hello"}'
    signature = identity.sign_b64(payload)
    assert DeviceIdentity.verify(identity.public_b64, payload, signature)


def test_tampered_payload_fails(tmp_path):
    identity = DeviceIdentity(tmp_path / "identity")
    signature = identity.sign_b64(b"original")
    assert not DeviceIdentity.verify(identity.public_b64, b"changed", signature)


def test_signature_from_another_device_fails(tmp_path):
    a = DeviceIdentity(tmp_path / "a")
    b = DeviceIdentity(tmp_path / "b")
    signature = a.sign_b64(b"payload")
    assert not DeviceIdentity.verify(b.public_b64, b"payload", signature)


def test_device_id_is_bound_to_the_key(tmp_path):
    identity = DeviceIdentity(tmp_path / "identity")
    assert DeviceIdentity.device_id_for(identity.public_b64) == identity.device_id


def test_short_code_is_symmetric_and_six_digits(tmp_path):
    a = DeviceIdentity(tmp_path / "a")
    b = DeviceIdentity(tmp_path / "b")
    code = short_code(a.fingerprint, b.fingerprint)
    assert code == short_code(b.fingerprint, a.fingerprint)
    assert len(code) == 6 and code.isdigit()


def test_pretty_fingerprint_groups_characters():
    pretty = pretty_fingerprint("ab" * 32)
    assert pretty.startswith("abab abab")
    assert len(pretty.replace(" ", "")) == 32


def test_tls_contexts_require_tls13(tmp_path):
    identity = DeviceIdentity(tmp_path / "identity")
    try:
        server = identity.server_context()
    except ssl.SSLError as exc:  # OpenSSL build without Ed25519 certificates
        pytest.skip("this OpenSSL cannot load an Ed25519 certificate: %s" % exc)
    assert server.minimum_version == ssl.TLSVersion.TLSv1_3
    assert identity.client_context().minimum_version == ssl.TLSVersion.TLSv1_3