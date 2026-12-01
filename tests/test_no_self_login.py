"""Commodity Radar must never log in to INDmoney itself; only the token keeper may."""
import pytest

from finplus_core.auth.indmoney_client import INDMoneyAuthClient, INDMoneyAuthError


def test_login_blocked_without_master_role(monkeypatch, tmp_path):
    monkeypatch.delenv("INDMONEY_AUTH_ROLE", raising=False)
    monkeypatch.setenv("INDMONEY_TOTP_SECRET", "JBSWY3DPEHPK3PXP")
    client = INDMoneyAuthClient(token_file_path=tmp_path / "t.json", env_file_path=tmp_path / ".env")
    monkeypatch.setattr(client, "_execute_token_request", lambda **k: pytest.fail("must not log in"))
    with pytest.raises(INDMoneyAuthError):
        client.generate_fresh_token()


def test_no_default_admin_password(monkeypatch, tmp_path):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    client = INDMoneyAuthClient(token_file_path=tmp_path / "t.json", env_file_path=tmp_path / ".env")
    assert client._fetch_token_from_master() is None
