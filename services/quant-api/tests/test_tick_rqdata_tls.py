import stat
from types import SimpleNamespace

import pytest

from app.market_data import tick_rqdata_client as client


def test_macos_tick_tls_uses_system_roots_only_without_an_explicit_override(monkeypatch):
    roots = []
    context = SimpleNamespace(
        cert_store_stats=lambda: {"x509_ca": len(roots)},
        load_verify_locations=lambda *, cafile: roots.append(cafile),
    )
    bundle = SimpleNamespace(
        stat=lambda: SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644),
    )
    monkeypatch.setattr(client, "create_default_context", lambda: context)
    monkeypatch.setattr(client, "get_default_verify_paths", lambda: SimpleNamespace(capath=None))
    monkeypatch.setattr(client, "platform", "darwin")
    monkeypatch.setattr(client, "_MACOS_CA_BUNDLE", bundle)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)

    assert client._verified_tls_context() is context
    assert roots == [str(bundle)]

    roots.clear()
    monkeypatch.setenv("SSL_CERT_FILE", "/explicit/custom-ca.pem")
    with pytest.raises(ValueError, match="TICK_RQDATA_CA_TRUST_UNAVAILABLE"):
        client._verified_tls_context()
    assert roots == []
