# Deploy to Azure (one-time setup)

Do this only after Hardik approves the deploy. Everything goes in the resource group you were given.
After setup, every push to `main` deploys by itself (GitHub Actions).

You need: Azure portal access to the resource group, `az login` on your laptop, admin on the GitHub repo.
Names below (`aays-meta-...`) are suggestions; use the team's naming if it has one.

**Two ways to host it. Pick one:**

| | A. Page + API (steps 1-5) | B. One app (step 6, free plan) |
|---|---|---|
| Azure resources | Static Web App **Standard** + App Service **B1** | One App Service (**F1 free** or B1) |
| Sign-in | Static Web Apps (`AUTH_MODE=swa`) | App Service Authentication (`AUTH_MODE=easyauth`) |
| Scheduled scans | Run on time (*Always on*) | F1 sleeps after about 20 idle minutes; scans run only while it's awake |
| Limits | None that matter here | F1: 60 CPU minutes a day, 1 GB memory |

B is for trying CatOS with the team before paying for A. Moving from B to A later only changes hosting, not data.

## 1. Key Vault (secrets)

1. Portal > **Key vaults** > Create: name `aays-meta-kv`, same region as the rest, permission model **Azure RBAC**.
2. Key vault > **Access control (IAM)** > Add role assignment > **Key Vault Secrets Officer** > yourself
   (lets you add secrets; the app itself only gets read access in step 2).
3. Add the secrets the app needs (names must match `backend/app/core/secrets.py`). Snowflake key:
   ```powershell
   az keyvault secret set --vault-name aays-meta-kv --name snowflake-private-key --file snowflake_key.p8
   ```
4. On your laptop, put `KEY_VAULT_URL=https://aays-meta-kv.vault.azure.net/` in `backend/.env` and remove
   `SNOWFLAKE_PRIVATE_KEY_PATH`. Restart; the terminal shows `Secrets from Key Vault: snowflake-private-key`.
   Now you can delete the `.p8` file from the project folder.

## 2. App Service (the API)

1. Portal > **App Services** > Create > Web App: name `aays-meta-api`, **Code**, **Python 3.12**, **Linux**,
   plan **B1** or larger (B1 has *Always on*, which the scan scheduler needs).
2. App Service > **Identity** > System assigned > **On**. This is the app's Managed Identity.
3. Give that identity access:
   - Key Vault > Access control (IAM) > **Key Vault Secrets User** > the app (`aays-meta-api`).
   - Azure SQL: in the database's Query editor (signed in as the Entra admin) run:
     ```sql
     CREATE USER [aays-meta-api] FROM EXTERNAL PROVIDER;
     ALTER ROLE db_datareader ADD MEMBER [aays-meta-api];
     ALTER ROLE db_datawriter ADD MEMBER [aays-meta-api];
     ALTER ROLE db_ddladmin  ADD MEMBER [aays-meta-api];   -- the app creates its own tables on first start
     ```
   - Databricks: ask the workspace admin to add the app's identity as a service principal and grant it the
     same catalog access you have (BROWSE / USE CATALOG / USE SCHEMA, plus system.access for lineage).
     If the admin made a separate service principal with a secret instead (App registration > Certificates
     & secrets), keep its three values only in Key Vault as `sp-client-id`, `sp-client-secret` and
     `tenant-id`. CatOS reads them at start-up and signs in to Databricks as that service principal.
     Then the grants, **Can Use** on the SQL warehouse and **Can Run** on the DQX notebook go to *that*
     service principal. The secret made in Azure expires: note the date and renew it in time.
   - Key Vault: give the app's managed identity **Key Vault Secrets User** on the vault (not App
     Configuration Reader, and Contributor alone can't read secrets).
   - Storage (if used): **Storage Blob Data Reader** on the storage account.
4. App Service > **Configuration** (or Environment variables) > add:

   | Setting | Value |
   |---|---|
   | `SCM_DO_BUILD_DURING_DEPLOYMENT` | `true` (App Service installs requirements.txt) |
   | `AUTH_MODE` | `swa` |
   | `ADMIN_EMAILS` | your work email |
   | `KEY_VAULT_URL` | `https://aays-meta-kv.vault.azure.net/` |
   | `DATABASE_BACKEND` | `azure_sql` |
   | `AZURE_SQL_SERVER` / `AZURE_SQL_DATABASE` | as in your `.env` |
   | `DATABRICKS_HOST` | as in your `.env` |
   | `DATABRICKS_AUTH_TYPE` | `azure-msi` (only used if Key Vault has no service principal, see below) |
   | `DATABRICKS_WAREHOUSE_ID`, `SNOWFLAKE_*` (not the key) | as in your `.env` |
   | `ENABLE_FAKE_SOURCE` | `false` |

5. **Configuration > General settings**: Startup command `bash startup.sh`, **Always on: On**.
   `startup.sh` installs the SQL Server ODBC driver (App Service's Python image doesn't ship it) and then
   starts the API. Also add the app setting `WEBSITES_CONTAINER_START_TIME_LIMIT` = `600`, because the
   first start spends about a minute installing the driver.
6. **Scale out: keep 1 instance.** The scan scheduler runs inside the app; two instances would scan twice.

> **Check after the first deploy:** App Service > **Log stream** should show `startup: driver installed`
> (or `already present`) and then Uvicorn starting. If it shows `Can't open lib 'ODBC Driver 18 for SQL Server'`,
> the install step failed; the lines above it say why. The fallback is a small Docker image with the driver
> baked in.

## 3. Static Web App (the page)

1. Portal > **Static Web Apps** > Create: name `aays-meta-web`, plan **Standard** (needed to link the API),
   deployment source **Other** (GitHub Actions deploys it, step 4).
2. Static Web App > **APIs** > Production > **Link** > Backend type **Web App** > `aays-meta-api` > Link.
   From now on `https://<web-app>/api/...` reaches the API, and the API only accepts traffic that comes this way.
3. Static Web App > **Overview** > **Manage deployment token** > copy it for step 4.

Sign-in is already configured in `frontend/public/staticwebapp.config.json`: everyone must sign in with
Microsoft; the backend then checks their role.

## 4. GitHub (automatic deploys)

1. Push this folder to the team's GitHub repo (`.gitignore` already keeps `.env`, keys and `node_modules` out).
2. Let GitHub sign in to Azure without a stored password (OpenID Connect):
   ```powershell
   az ad app create --display-name aays-meta-github
   # note the appId and id it prints, then:
   az ad sp create --id <appId>
   az role assignment create --assignee <appId> --role "Website Contributor" --scope <App Service resource id>
   ```
   Then Entra ID > App registrations > `aays-meta-github` > **Certificates & secrets** > **Federated credentials** >
   Add > GitHub Actions > organization, repo, entity **Environment**, name **production**.
3. GitHub repo > Settings > **Environments** > create `production`.
4. GitHub repo > Settings > **Secrets and variables > Actions**:
   - Variables: `AZURE_CLIENT_ID` (appId), `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_WEBAPP_NAME` (`aays-meta-api`)
   - Secret: `AZURE_STATIC_WEB_APPS_API_TOKEN` (the token from step 3.3; it can only upload to that one web app)
5. Push to `main`. **Actions** tab: *Backend* runs tests then deploys the API; *Frontend* builds then deploys the page.

## 5. Check it

Open the static web app's URL > Microsoft sign-in > you land as Admin (from `ADMIN_EMAILS`).
Add the team under **People and roles**. App Service > **Log stream** shows the API's log if something fails.


## 6. One app on the free plan (option B instead of steps 3 and the Frontend deploy)

The API serves the built page itself from `backend/web`, so there's no Static Web App.

1. Do steps 1 and 2, but pick plan **F1 (Free)** in step 2.1, set `AUTH_MODE` = `easyauth` in step 2.4,
   and skip *Always on* in step 2.5 (F1 doesn't have it). Keep the startup command.
2. App Service > **Authentication** > Add identity provider > **Microsoft** > workforce tenant, create a new app
   registration, *Restrict access* = **Require authentication**, unauthenticated requests = **HTTP 302 redirect**.
   Everyone now signs in with their Aays account before any page or `/api` call reaches CatOS; CatOS then
   checks their role as before.
   - **Not allowed to create app registrations?** Ask an Entra admin to create one (single tenant, Web redirect URI
     `https://<app-service-host>/.auth/login/aad/callback`, **ID tokens** ticked, you as owner). Then choose
     *Provide the details of an existing app registration*: its client ID, **no client secret**, issuer
     `https://login.microsoftonline.com/<tenant-id>/v2.0`. With ID tokens only, there's no secret to store.
   - **People outside Aays**: invite them as guests (Entra ID > Users > Invite external user). They sign in with their
     own email; add the email CatOS shows on its "no access" page under User management.
3. Do step 4 (GitHub) without the Static Web Apps token, and add the repository **variable**
   `SERVE_PAGE_FROM_API` = `true`. The *Backend* workflow then builds the page into `backend/web` and deploys
   both together; the *Frontend* workflow only checks that the page builds.
4. Open `https://<app-service-name>.azurewebsites.net`: Microsoft sign-in, then CatOS.

5. **Deploy from a laptop** (no GitHub needed for a first test), from the project folder:
   ```
   cd frontend; npm run build; cd ..\backend
   .\.venv\Scripts\python -m tools.make_deploy_zip
   az webapp deploy -g data-pulse-rg -n aays-meta-api --src-path ..\catos.zip --type zip
   ```
   `tools.make_deploy_zip` packs the API and the built page (as `web/`), leaves out `.env`, `.venv`, local data
   and key files, then re-opens the zip and stops if anything secret-looking got in. It writes Linux-style
   paths; Windows PowerShell's `Compress-Archive` doesn't, and App Service can't unpack those properly.

   **Safe before sign-in is on:** with `AUTH_MODE=easyauth`, CatOS checks `WEBSITE_AUTH_ENABLED` (set by
   App Service) and answers every request except `/health` with "Sign-in isn't turned on" until it is. So
   nobody can fake the sign-in headers while Authentication is off.

   **Azure SQL networking:** the SQL server's *Networking* page must allow Azure services
   ("Allow Azure services and resources to access this server"), or the app can't reach its database.

> F1 counts CPU minutes. The first start after a sleep installs the ODBC driver again (about a minute), so
> the first page after a quiet spell is slow. If the team uses CatOS daily, B1 is the comfortable minimum.

## 7. Data quality (DQX)

1. In Databricks: **Workspace > Import** > `backend/dqx/catos_dqx.py`, into a shared folder (e.g. `Shared`), so the
   app's identity can be given access. Right-click > **Copy URL/path > Full path** to see its exact path; depending on
   the workspace it keeps the `.py` (e.g. `/Workspace/Shared/catos_dqx.py`).
   Open it once and add `databricks-labs-dqx` under **Environment > Dependencies**, then **Apply**, so runs reuse it.
   Re-importing a new version loses that dependency: add it again.
2. App setting `DQX_NOTEBOOK_PATH` = that exact path. Leave `DQX_CLUSTER_ID` empty to use **serverless jobs** compute,
   or set it to an all-purpose cluster's id.
3. The identity CatOS signs in to Databricks with (your `az login` on a laptop, the app's managed identity
   on Azure) needs: **CAN RUN** on the notebook, permission to run jobs on serverless (or **CAN ATTACH TO** the
   cluster), and **SELECT** on the tables it checks. DQX only reads the tables; it writes nothing back.
4. `MODULES` must include `dq` (it does by default).
5. On Azure the identity is the App Service's managed identity: a workspace admin adds it as a **service principal**
   (Microsoft Entra ID managed, the identity's application ID from
   `az ad sp show --id $(az webapp identity show -g <rg> -n <app> --query principalId -o tsv) --query appId -o tsv`).

## 8. Power BI

1. Laptop: nothing to set; it reads the workspaces your `az login` account is a member of.
2. Azure: add the app's identity to each workspace (**Manage access > Add**, Contributor), and a Fabric admin turns on
   *Service principals can use Fabric APIs* for a security group that contains it.
3. In CatOS: Admin portal > Connectors > **Power BI** > Connect, pick a workspace and its semantic models.
   Scan the SQL database the models read too, so lineage can link model tables to it.
