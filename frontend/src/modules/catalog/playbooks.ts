// The playbooks: short step-by-step guides for the jobs people do in CatOS. Content only (no server data),
// so they live here as plain data. `to` on a step is the page where that step happens.
import type { Permission } from "../../lib/types";

export interface Step { title: string; body: string; to?: [string, string] }
export interface Playbook {
  slug: string; title: string; summary: string; who: string; minutes: number;
  icon: "plug" | "product" | "scans" | "bolt" | "domains" | "key";
  perm?: Permission;       // only shown to people who can do it
  steps: Step[]; tips?: string[];
}

export const PLAYBOOKS: Playbook[] = [
  {
    slug: "connect-a-source", title: "Connect a new source", icon: "plug", perm: "sources.manage", minutes: 10,
    who: "Admins and data engineers",
    summary: "Add a Databricks workspace, Snowflake account or SQL Server database, pick the schemas to scan, and run the first scan.",
    steps: [
      { title: "Check the server settings", body: "Each platform's address comes from the server's settings, not the page: DATABRICKS_HOST, SNOWFLAKE_ACCOUNT or SQLSERVER_SERVER. Secrets live in Azure Key Vault, never in .env. If a platform says \"not configured\", an admin sets these once." },
      { title: "Open Connectors and pick the platform", body: "Under Available connectors, choose Connect on the platform. Give the source a name people will recognise, like \"Sales lakehouse\".", to: ["/admin/connectors", "Connectors"] },
      { title: "Test the connection", body: "Test connection signs in with CatOS's identity (your az login on a laptop, the managed identity on Azure) and lists what it can see. An empty list usually means the identity has no access yet." },
      { title: "Choose schemas and how often", body: "Tick the schemas to catalog and a schedule: manual, daily or weekly. Start with one schema and manual; widen it once the first scan looks right." },
      { title: "Run the first scan and review it", body: "Scans arrive as drafts. Nothing reaches the catalog until someone approves the scan, so check the table count and the notes first. They're listed under Connectors, below the sources.", to: ["/admin/connectors", "Connectors"] },
    ],
    tips: ["Unity Catalog lineage needs a SQL warehouse; without one CatOS asks the lineage API table by table, which is slower.",
           "Tags and lineage are extras: if CatOS can't read them, the scan still succeeds and says so in its notes."],
  },
  {
    slug: "review-a-scan", title: "Review and approve a scan", icon: "scans", perm: "scans.verify", minutes: 5,
    who: "Admins, data engineers and data stewards",
    summary: "Check what a scan found before it replaces what people see in the catalog.",
    steps: [
      { title: "Open the scan", body: "The bell and MyCat show scans waiting for you. Stewards only see scans of schemas in their data products.", to: ["/me", "MyCat"] },
      { title: "Compare with last time", body: "Look at the tables added, removed and changed. A schema that suddenly lost most of its tables usually means a permission changed, not that the tables are gone." },
      { title: "Read the notes", body: "Notes say what CatOS couldn't read: columns of a view, tags, lineage. Decide whether that matters for this schema." },
      { title: "Approve or reject", body: "Approve replaces the catalog's copy of this schema with the scan. Reject keeps what the catalog has and records why." },
    ],
  },
  {
    slug: "fix-a-failed-scan", title: "Fix a failed scan", icon: "bolt", perm: "sources.manage", minutes: 10,
    who: "Admins and data engineers",
    summary: "The usual reasons a scan fails, what the message means, and what to change.",
    steps: [
      { title: "Read the error on the source", body: "Connectors shows the last error under the source's status. In Scans, further down, choose Why it failed for the full message.", to: ["/admin/connectors", "Connectors"] },
      { title: "\"not configured\"", body: "A setting is missing on the server, such as DATABRICKS_HOST or SQLSERVER_SERVER. Set it in backend/.env (laptop) or the App Service settings (Azure) and restart." },
      { title: "\"permission\", \"not authorized\" or \"login failed\"", body: "CatOS's identity can't see that object. In Databricks it needs USE CATALOG, USE SCHEMA and BROWSE or SELECT. In SQL Server it needs a user in that database (CREATE USER ... FROM EXTERNAL PROVIDER)." },
      { title: "Firewall error 40615", body: "Azure SQL refused your IP address. Add it on the SQL server's Networking page, or ask an admin to." },
      { title: "Run it again", body: "Use Run now on the schema. A good scan arrives as a draft for review as usual." },
    ],
  },
  {
    slug: "set-up-a-data-product", title: "Set up a data product", icon: "product", perm: "products.create", minutes: 5,
    who: "Admins and product owners",
    summary: "Group one or two schemas into a data product, give it an owner, and assign stewards.",
    steps: [
      { title: "Create the product", body: "Name it for what people use it for (\"Sales 360\"), not where it lives. Pick the one or two scanned schemas it combines.", to: ["/products", "Data products"] },
      { title: "Set the owner", body: "Whoever creates a product owns it. An admin can add other owners under User management." },
      { title: "Assign stewards", body: "Stewards review scans of the product's schemas. Give someone the Data steward role and tick this product.", to: ["/admin/users", "User management"] },
      { title: "Put it in a domain", body: "Domains group products by line of business. Tables that carry their own 'domain' tag go by the tag instead.", to: ["/admin/domains", "Domains"] },
    ],
  },
  {
    slug: "organise-domains", title: "Organise tables into domains", icon: "domains", perm: "domains.manage", minutes: 10,
    who: "Admins",
    summary: "Use domains and Unity Catalog tags so every table sits in the right part of the business.",
    steps: [
      { title: "Create the domains", body: "Start with your lines of business, such as Supply, Inventory and Master data.", to: ["/admin/domains", "Domains"] },
      { title: "Tag tables in the source", body: "In Databricks, ALTER TABLE ... SET TAGS ('domain' = 'Inventory'). The tag wins over the data product, so one schema can hold several domains." },
      { title: "Rescan and approve", body: "Tags are read during a scan. After approval, Domains lists every tag value it found." },
      { title: "Create missing domains from tags", body: "A tag value with no matching domain shows a Create domain button. Spelling doesn't matter: master_data matches Master data." },
    ],
  },
  {
    slug: "request-access", title: "Request access to data", icon: "key", minutes: 2,
    who: "Everyone",
    summary: "Ask for read or write access to a table or a data product, and follow the answer.",
    steps: [
      { title: "Find the table or product", body: "Search from Home, or open Discover.", to: ["/catalog", "Discover"] },
      { title: "Choose Request access", body: "Pick read or write and say what it's for. A clear reason gets a faster yes." },
      { title: "Wait for the owner", body: "The data product's owners decide. You'll see the answer, and any note, in MyCat.", to: ["/me", "MyCat"] },
      { title: "Hand on the grant", body: "Once approved, MyCat shows the exact GRANT statement. Send it to whoever manages the platform; CatOS doesn't change permissions itself." },
    ],
  },
];
