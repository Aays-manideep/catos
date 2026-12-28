import type { AppModule } from "../../app/modules";
import { AuditPage } from "./AuditPage";
import { DomainsPage } from "./DomainsPage";
import { MarketsPage } from "./MarketsPage";
import { SettingsPage } from "./SettingsPage";

// Admin = people, roles and sign-in (app/admin on the server), domain management and the audit log. Only admins see these tabs.
export const adminModule: AppModule = {
  name: "admin",
  pages: [
    { path: "/admin/users", title: "User management", element: <SettingsPage />, perm: "users.manage",
      tab: { label: "User management", order: 4 } },
    { path: "/admin/domains", title: "Domains", perm: "domains.manage", element: <DomainsPage />,
      tab: { label: "Domains", order: 5 } },
    // Values are added while creating a data product (step 4); this page only tidies them. Linked from there
    // and from Data products, not a tab of its own.
    { path: "/admin/markets", title: "Regions and markets", perm: "domains.manage", element: <MarketsPage /> },
    { path: "/admin/audit", title: "Audit log", perm: "users.manage", element: <AuditPage />,
      tab: { label: "Audit log", order: 6 } },
  ],
};
