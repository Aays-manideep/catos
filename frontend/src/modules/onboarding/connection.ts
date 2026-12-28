// How each source type connects. The server reads these settings (laptop: backend/.env, Azure: App Service
// settings); secrets come from Azure Key Vault (backend/app/core/secrets.py). Nothing here is secret.
export interface ConnectionInfo { settings: string[]; signIn: string; secret?: string }

export const CONNECTION: Record<string, ConnectionInfo> = {
  unity: {
    settings: ["DATABRICKS_HOST", "DATABRICKS_WAREHOUSE_ID (optional, faster lineage)"],
    signIn: "A service principal whose secret is read from Key Vault (sp-client-id, sp-client-secret, tenant-id). Without one: the app's managed identity on Azure, your az login on a laptop.",
  },
  snowflake: {
    settings: ["SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_ROLE", "SNOWFLAKE_WAREHOUSE"],
    signIn: "Key-pair sign-in. The private key is read from Key Vault.",
    secret: "snowflake-private-key",
  },
  adls: {
    settings: ["AZURE_STORAGE_ACCOUNT"],
    signIn: "Managed identity with the Storage Blob Data Reader role. No secret to store.",
  },
  sqlserver: {
    settings: ["SQLSERVER_SERVER (empty = CatOS's own Azure SQL server)", "SQLSERVER_DATABASES (optional)"],
    signIn: "Microsoft Entra: managed identity on Azure, your az login on a laptop. The identity needs a user in each database. No secret to store.",
  },
  postgres: {
    settings: ["POSTGRES_HOST", "POSTGRES_USER (your role in Postgres)", "POSTGRES_DATABASES (optional)"],
    signIn: "Microsoft Entra by default: managed identity on Azure, your az login on a laptop. Servers without Entra use a password from Key Vault.",
    secret: "postgres-password (only with POSTGRES_AUTH=password)",
  },
  powerbi: {
    settings: ["POWERBI_WORKSPACES (optional: only these workspaces)"],
    signIn: "Microsoft Entra: managed identity on Azure, your az login on a laptop. It sees the workspaces that identity is a member of and needs Build on their semantic models. No secret to store.",
  },
  fake: { settings: [], signIn: "Built-in sample data. Nothing to connect." },
};
