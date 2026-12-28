"""Secrets from Key Vault and sign-in through Azure Static Web Apps / App Service."""

import base64
import json
from types import SimpleNamespace

import pytest

from app.core.auth import signed_in_email
from app.core.secrets import SECRETS, load_secrets


# ------------------------------------------------------------- Key Vault
class FakeVault:
    """Stands in for azure.keyvault.secrets.SecretClient."""
    def __init__(self, secrets: dict, fail_with: Exception | None = None):
        self.secrets, self.fail_with, self.asked = secrets, fail_with, []

    def get_secret(self, name):
        self.asked.append(name)
        if self.fail_with:
            raise self.fail_with
        if name not in self.secrets:
            raise type("ResourceNotFoundError", (Exception,), {})(f"{name} not found")
        return SimpleNamespace(value=self.secrets[name])


def settings_with_vault(**values):
    base = {field: None for field in SECRETS.values()}
    base["key_vault_url"] = "https://test-kv.vault.azure.net/"
    base.update(values)
    return SimpleNamespace(**base)


def test_no_vault_configured_means_nothing_is_read():
    s = settings_with_vault(key_vault_url=None)
    vault = FakeVault({"snowflake-private-key": "KEY"})
    assert load_secrets(s, vault) == [] and vault.asked == []


def test_secrets_fill_empty_settings_and_missing_ones_are_skipped():
    s = settings_with_vault()
    loaded = load_secrets(s, FakeVault({"snowflake-private-key": "-----BEGIN PRIVATE KEY-----..."}))
    assert loaded == ["snowflake-private-key"]
    assert s.snowflake_private_key.startswith("-----BEGIN") and s.snowflake_password is None


def test_the_service_principal_from_azure_is_read_from_the_vault():
    # The names our Key Vault (aays-meta-kv) uses: client id, its Azure-made secret and the tenant.
    s = settings_with_vault()
    loaded = load_secrets(s, FakeVault({"sp-client-id": "00dfbb55", "sp-client-secret": "s3cret",
                                        "tenant-id": "f9233a40"}))
    assert sorted(loaded) == ["sp-client-id", "sp-client-secret", "tenant-id"]
    assert (s.databricks_client_id, s.databricks_client_secret, s.databricks_tenant_id) == ("00dfbb55", "s3cret", "f9233a40")


def test_a_client_id_in_app_settings_wins_over_the_vault():
    s = settings_with_vault(databricks_client_id="from-settings")
    load_secrets(s, FakeVault({"sp-client-id": "from-vault", "sp-client-secret": "s"}))
    assert s.databricks_client_id == "from-settings" and s.databricks_client_secret == "s"


def test_a_value_already_set_is_not_overwritten():
    s = settings_with_vault(snowflake_private_key="from-app-settings")
    vault = FakeVault({"snowflake-private-key": "from-vault"})
    load_secrets(s, vault)
    assert s.snowflake_private_key == "from-app-settings" and "snowflake-private-key" not in vault.asked


def test_no_permission_stops_after_the_first_try_and_the_app_still_starts():
    err = type("ClientAuthenticationError", (Exception,), {})("not allowed")
    vault = FakeVault({}, fail_with=err)
    assert load_secrets(settings_with_vault(), vault) == []
    assert len(vault.asked) == 1


# ------------------------------------------------------------- sign-in
def b64(obj) -> str:
    return base64.b64encode(json.dumps(obj).encode()).decode().rstrip("=")   # Azure may drop padding


def test_static_web_apps_principal():
    h = {"x-ms-client-principal": b64({"identityProvider": "aad", "userId": "abc",
                                       "userDetails": "Priya@AaysAnalytics.com", "userRoles": ["anonymous", "authenticated"]})}
    assert signed_in_email(h, "swa", None) == "priya@aaysanalytics.com"


def test_static_web_apps_ignores_the_dev_header_and_anonymous_or_broken_principals():
    assert signed_in_email({"x-dev-user": "admin@x.com"}, "swa", "admin@x.com") is None
    anon = {"x-ms-client-principal": b64({"userDetails": "x@y.com", "userRoles": ["anonymous"]})}
    assert signed_in_email(anon, "swa", None) is None
    assert signed_in_email({"x-ms-client-principal": "not base64 json!"}, "swa", None) is None


def test_app_service_principal_with_claims():
    p = {"auth_typ": "aad", "name_typ": "preferred_username",
         "claims": [{"typ": "preferred_username", "val": "Kiran@aays.com"}, {"typ": "name", "val": "Kiran"}]}
    assert signed_in_email({"x-ms-client-principal": b64(p)}, "easyauth", None) == "kiran@aays.com"
    assert signed_in_email({"x-ms-client-principal-name": "a@b.com"}, "easyauth", None) == "a@b.com"


def test_start_up_checks_the_sign_in_mode():
    pytest.importorskip("fastapi")
    from app.main import check_sign_in
    azure = {"WEBSITE_SITE_NAME": "aays-metadata-api"}
    check_sign_in(SimpleNamespace(auth_mode="swa"), environ=azure)
    with pytest.raises(RuntimeError, match="laptop only"):
        check_sign_in(SimpleNamespace(auth_mode="dev"), environ=azure)
    with pytest.raises(RuntimeError, match="AUTH_MODE"):
        check_sign_in(SimpleNamespace(auth_mode="open"), environ={})


# ---- deployed before sign-in is on: serve nothing ----

def _app(environ, monkeypatch, tmp_path, auth_mode="easyauth"):
    import app.main as main
    fastapi = pytest.importorskip("fastapi")
    if not hasattr(fastapi.FastAPI, "middleware"):      # a stand-in without the real FastAPI stack
        pytest.skip("needs the real FastAPI")
    from app.core.database import Database
    from test.helpers import make_settings
    for k in ("WEBSITE_SITE_NAME", "WEBSITE_AUTH_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    for k, v in environ.items():
        monkeypatch.setenv(k, v)
    return main.create_app(make_settings(auth_mode=auth_mode), Database(str(tmp_path / "guard.db")),
                           start_background=False)


def test_on_azure_without_sign_in_everything_is_closed(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    client = TestClient(_app({"WEBSITE_SITE_NAME": "aays-meta-api"}, monkeypatch, tmp_path))
    headers = {"x-ms-client-principal-name": "admin@aays.com"}       # a faked header must not get in
    r = client.get("/api/summary", headers=headers)
    assert r.status_code == 503 and "Sign-in isn't turned on" in r.json()["detail"]
    assert client.get("/").status_code == 503
    assert client.get("/health").status_code == 200


def test_on_azure_with_sign_in_on_the_app_serves(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    client = TestClient(_app({"WEBSITE_SITE_NAME": "aays-meta-api", "WEBSITE_AUTH_ENABLED": "True"}, monkeypatch, tmp_path))
    assert client.get("/api/summary").status_code == 401                # signed out: the usual answer


def test_the_reason_is_only_for_easyauth_on_azure():
    from app.main import sign_in_off_reason
    assert sign_in_off_reason(SimpleNamespace(auth_mode="easyauth"), environ={}) is None          # laptop
    assert sign_in_off_reason(SimpleNamespace(auth_mode="swa"), environ={"WEBSITE_SITE_NAME": "x"}) is None
    assert sign_in_off_reason(SimpleNamespace(auth_mode="easyauth"), environ={"WEBSITE_SITE_NAME": "x"})


def test_no_role_on_the_vault_stops_after_one_clear_warning(caplog):
    class Forbidden(Exception):
        status_code = 403
    calls = []

    class Vault:
        def get_secret(self, name):
            calls.append(name)
            raise Forbidden("(Forbidden) Caller is not authorized to perform action on resource.")
    s = settings_with_vault()
    with caplog.at_level("WARNING"):
        assert load_secrets(s, Vault()) == []
    assert len(calls) == 1                                  # not one attempt (and one warning) per secret
    assert "Key Vault Secrets User" in caplog.text and caplog.text.count("Forbidden") == 1
