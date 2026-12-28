"""
Tests for the deployment-related settings:
  - Snowflake private key given as TEXT (how it arrives from Azure Key Vault)
  - hiding the fake source in production
"""

from types import SimpleNamespace

import pytest

from app.core.connectors import registry as connector_registry
from app.core.connectors.base import NotConfiguredError
from app.core.connectors.registry import UnknownSourceError, available_sources, get_connector
from app.core.connectors.snowflake import SnowflakeConnector, load_private_key_der

serialization = pytest.importorskip("cryptography.hazmat.primitives.serialization")
rsa = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")


@pytest.fixture(scope="module")
def key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ).decode()


def _settings(**overrides):
    base = dict(
        snowflake_account="ORG-ACCT", snowflake_user="METADATA_SVC", snowflake_role="METADATA_READER",
        snowflake_warehouse="COMPUTE_WH", snowflake_private_key=None, snowflake_private_key_path=None,
        snowflake_private_key_password=None, snowflake_authenticator=None, snowflake_password=None,
        page_size=500,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("variant", ["pem", "escaped_newlines", "body_only"])
def test_key_text_formats_all_work(key_pem, variant):
    expected = load_private_key_der(key_pem)
    if variant == "escaped_newlines":       # how some tools store multi-line secrets
        text = key_pem.replace("\n", "\\n")
    elif variant == "body_only":            # pasted without BEGIN/END lines
        text = "".join(key_pem.strip().splitlines()[1:-1])
    else:
        text = key_pem
    assert load_private_key_der(text) == expected


def test_key_text_is_preferred_over_file(key_pem):
    params = SnowflakeConnector.connection_params(
        _settings(snowflake_private_key=key_pem, snowflake_private_key_path="C:/old/key.p8"),
    )
    assert "private_key" in params and isinstance(params["private_key"], bytes)
    assert "private_key_file" not in params


def test_key_file_still_works_locally():
    params = SnowflakeConnector.connection_params(_settings(snowflake_private_key_path="snowflake_key.p8"))
    assert params["private_key_file"] == "snowflake_key.p8"


def test_broken_key_text_gives_clear_error():
    with pytest.raises(NotConfiguredError, match="SNOWFLAKE_PRIVATE_KEY could not be read"):
        SnowflakeConnector.connection_params(_settings(snowflake_private_key="not a key"))


def test_fake_source_can_be_hidden(monkeypatch):
    monkeypatch.setattr(connector_registry, "_fake_enabled", lambda: False)
    assert "fake" not in available_sources()
    with pytest.raises(UnknownSourceError):
        get_connector("fake")


def test_fake_source_visible_by_default(monkeypatch):
    monkeypatch.setattr(connector_registry, "_fake_enabled", lambda: True)
    assert "fake" in available_sources()
