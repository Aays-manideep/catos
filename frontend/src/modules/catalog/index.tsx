import type { AppModule } from "../../app/modules";
import { Icon } from "../../ui/Icons";
import { BrowsePage } from "./BrowsePage";
import { CustomisePage } from "./CustomisePage";
import { HomePage } from "./HomePage";
import { DomainTreePage } from "./DomainTreePage";
import { MyCatPage } from "./MyCatPage";
import { OnboardFlowPage, OnboardPage } from "./OnboardPages";
import { PlaybookPage, PlaybooksPage } from "./PlaybooksPage";
import { ProductPage } from "./ProductPage";
import { ProductsPage } from "./ProductsPage";
import { TablePage } from "./TablePage";

// Catalog = verified tables, columns, lineage and data products (app/catalog on the server).
export const catalogModule: AppModule = {
  name: "catalog",
  pages: [
    { path: "/", title: "Home", element: <HomePage />, bare: true, nav: { label: "Home", icon: <Icon.home />, section: "discover", order: 1 } },
    { path: "/me", title: "MyCat", element: <MyCatPage />, nav: { label: "MyCat", icon: <Icon.user />, section: "discover", order: 1.5 } },
    { path: "/onboard", title: "Onboard", element: <OnboardPage />, wide: true, activeFor: "/onboard/",
      nav: { label: "Onboard", icon: <Icon.plus />, section: "discover", order: 1.7 } },
    { path: "/onboard/:id", title: "Onboard", element: <OnboardFlowPage /> },
    { path: "/domains", title: "Domains", element: <DomainTreePage />, wide: true, nav: { label: "Domains", icon: <Icon.domains />, section: "discover", order: 2.5 } },
    { path: "/catalog", title: "Data discovery", element: <BrowsePage />, wide: true, activeFor: "/catalog/",
      nav: { label: "Data discovery", icon: <Icon.browse />, section: "discover", order: 2 } },
    { path: "/catalog/:id", title: "Table", element: <TablePage /> },
    { path: "/products/:id", title: "Data product", element: <ProductPage /> },
    { path: "/products", title: "Data products", element: <ProductsPage />, activeFor: "/products/", nav: { label: "Data products", icon: <Icon.product />, section: "discover", order: 3 } },
    // Reached from the account menu, not the sidebar.
    { path: "/playbooks", title: "Playbooks", element: <PlaybooksPage />, activeFor: "/playbooks/" },
    { path: "/playbooks/:slug", title: "Playbook", element: <PlaybookPage /> },
    { path: "/customise", title: "Customise", element: <CustomisePage /> },
  ],
};
