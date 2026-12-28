"""
Secrets from Azure Key Vault.

Rule for this project: no passwords, keys or tokens in .env. Instead:

  .env (or App Service settings)   KEY_VAULT_URL=https://<vault-name>.vault.azure.net/
  Key Vault                        holds the secrets below
  Who may read them                laptop: you (az login)  |  Azure: the App Service's Managed Identity
                                   both need the "Key Vault Secrets User" role on the vault

At start-up each setting below that is still empty is filled from the vault secret of the same
meaning. A secret that doesn't exist is simply skipped (that source then says "not configured").

  Key Vault secret name              -> setting
  snowflake-private-key              -> snowflake_private_key            (the whole .p8 file text)
  snowflake-private-key-password     -> snowflake_private_key_password   (only if the key is encrypted)
  snowflake-password                 -> snowflake_password               (trial accounts only)
  databricks-client-secret           -> databricks_client_secret         (a secret made in Databricks)
  sp-client-id                       -> databricks_client_id             (service principal made in Azure / Entra)
  sp-client-secret                   -> databricks_client_secret         (its secret, made in Azure)
  tenant-id                          -> databricks_tenant_id             (its tenant; tells CatOS to sign in the Azure way)
  azure-storage-connection-string    -> azure_storage_connection_string  (only if not using az login)
  postgres-password                  -> postgres_password                (only with POSTGRES_AUTH=password)
"""

import logging
from typing import Optional, Protocol

log = logging.getLogger("uvicorn.error")

SECRETS = {
    "snowflake-private-key": "snowflake_private_key",
    "snowflake-private-key-password": "snowflake_private_key_password",
    "snowflake-password": "snowflake_password",
    "databricks-client-secret": "databricks_client_secret",
    "sp-client-id": "databricks_client_id",
    "sp-client-secret": "databricks_client_secret",
    "tenant-id": "databricks_tenant_id",
    "azure-storage-connection-string": "azure_storage_connection_string",
    "postgres-password": "postgres_password",
}


class VaultClient(Protocol):
    def get_secret(self, name: str): ...          # returns an object with .value


def _client(vault_url: str) -> VaultClient:
    from azure.identity import DefaultAzureCredential   # az login on a laptop, Managed Identity on Azure
    from azure.keyvault.secrets import SecretClient
    return SecretClient(vault_url=vault_url, credential=DefaultAzureCredential(exclude_interactive_browser_credential=True))


def load_secrets(settings, client: Optional[VaultClient] = None) -> list[str]:
    """Fill empty secret settings from Key Vault. Returns the secret names that were loaded."""
    if not getattr(settings, "key_vault_url", None):
        return []
    try:
        client = client or _client(settings.key_vault_url)
    except ImportError as exc:
        log.warning("KEY_VAULT_URL is set but %s isn't installed (pip install -r requirements.txt)", exc.name)
        return []
    loaded = []
    for name, field in SECRETS.items():
        if getattr(settings, field, None):
            continue                                   # already set some other way
        try:
            value = client.get_secret(name).value
        except Exception as exc:                       # noqa: BLE001  (not found, no permission, network...)
            if type(exc).__name__ == "ResourceNotFoundError":
                continue                               # this secret isn't used here
            if getattr(exc, "status_code", None) == 403:   # no role on the vault: every secret fails the same way
                log.warning("Key Vault refused access (Forbidden), so no secrets were read. Give this identity the "
                            "'Key Vault Secrets User' role on the vault (Access control (IAM)), then restart.")
                break
            log.warning("Could not read secret '%s' from Key Vault: %s", name, str(exc).splitlines()[0])
            if type(exc).__name__ in ("ClientAuthenticationError", "CredentialUnavailableError"):
                break                                  # every other secret would fail the same way
            continue
        if value:
            setattr(settings, field, value)
            loaded.append(name)
    if loaded:
        log.info("Secrets from Key Vault: %s", ", ".join(loaded))   # names only, never values
    return loaded
