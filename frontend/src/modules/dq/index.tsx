import type { AppModule } from "../../app/modules";
import { Icon } from "../../ui/Icons";
import { QualityPage } from "./QualityPage";

// Data quality = Databricks DQX checks and scores (app/dq on the server). Its panel on the table page
// (QualityPanel) shows whenever this module is on.
export const dqModule: AppModule = {
  name: "dq",
  pages: [
    { path: "/quality", title: "Data quality", element: <QualityPage />,
      nav: { label: "Data quality", icon: <Icon.quality />, section: "discover", order: 6 } },
  ],
};
