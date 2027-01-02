"""
Loomstead, a made-up clothing company: the demo catalog the sample source shows when DEMO_DATA=true.

It mirrors the shape of a real lake so every CatOS page has something to show on a laptop: raw tables from SAP,
Salesforce and Oracle, planning and finance tables, gold tables built from them, and reports at the end of the
lineage. Every name, column and number here is invented.

TABLES:   schema -> table -> (description, [(column, type, nullable, description), ...])
REPORTS:  schema -> report -> description           (reports have no columns)
LINEAGE:  (source, target) pairs, full names inside the demo catalog
"""

CATALOG = "loomstead_demo"

TABLES: dict[str, dict[str, tuple[str, list[tuple[str, str, bool, str]]]]] = {
    "sap_inventory": {
        "stock_levels": ("Units on hand per material, plant and storage location, refreshed nightly from SAP MM.", [
            ("material_id", "STRING", False, "SAP material number of the style, colour and size"),
            ("plant_id", "STRING", False, "Plant or store holding the stock"),
            ("storage_location", "STRING", True, "Bin or storage location inside the plant"),
            ("qty_on_hand", "INT", True, "Units physically in stock"),
            ("qty_reserved", "INT", True, "Units promised to open orders"),
            ("snapshot_date", "DATE", False, "Day the stock was counted"),
            ("loaded_at", "TIMESTAMP", True, "When the row reached the lake"),
        ]),
        "goods_movements": ("Every receipt, issue and transfer of stock, one row per SAP material document line.", [
            ("document_id", "STRING", False, "SAP material document number"),
            ("line_no", "INT", False, "Line inside the document"),
            ("material_id", "STRING", False, "Material moved"),
            ("plant_id", "STRING", False, "Plant where it moved"),
            ("movement_type", "STRING", True, "SAP movement type, e.g. 101 goods receipt, 601 delivery"),
            ("quantity", "INT", True, "Units moved; negative for issues"),
            ("posted_at", "TIMESTAMP", True, "When it was posted in SAP"),
        ]),
        "warehouses": ("Distribution centres and stores that hold stock.", [
            ("plant_id", "STRING", False, "SAP plant code"),
            ("name", "STRING", True, "Warehouse or store name"),
            ("city", "STRING", True, "City"),
            ("country", "STRING", True, "ISO country code"),
            ("kind", "STRING", True, "dc, store or outlet"),
        ]),
        "stock_transfers": ("Planned and shipped moves of stock between plants.", [
            ("transfer_id", "STRING", False, "Transfer order number"),
            ("from_plant", "STRING", False, "Sending plant"),
            ("to_plant", "STRING", False, "Receiving plant"),
            ("material_id", "STRING", False, "Material"),
            ("quantity", "INT", True, "Units"),
            ("status", "STRING", True, "planned, shipped or received"),
        ]),
        "cycle_counts": ("Spot counts of bins, compared with system stock.", [
            ("count_id", "STRING", False, "Count document"),
            ("plant_id", "STRING", False, "Plant counted"),
            ("material_id", "STRING", False, "Material counted"),
            ("counted_qty", "INT", True, "Units found"),
            ("system_qty", "INT", True, "Units SAP expected"),
            ("counted_on", "DATE", True, "Day of the count"),
        ]),
    },
    "sap_master_data": {
        "materials": ("One row per sellable material (style, colour and size) with its hierarchy.", [
            ("material_id", "STRING", False, "SAP material number"),
            ("style_id", "STRING", False, "Style the material belongs to"),
            ("colour_code", "STRING", True, "Colour code"),
            ("size_code", "STRING", True, "Size from the size grid"),
            ("category", "STRING", True, "Tops, bottoms, outerwear, accessories"),
            ("unit_cost", "DECIMAL(10,2)", True, "Standard cost per unit in INR"),
            ("created_at", "TIMESTAMP", True, "When the material was created in SAP"),
        ]),
        "styles": ("Styles and the season they were designed for.", [
            ("style_id", "STRING", False, "Style number"),
            ("style_name", "STRING", True, "Name used by merchandisers"),
            ("season", "STRING", True, "Season code, e.g. SS27"),
            ("brand", "STRING", True, "Brand line"),
            ("retail_price", "DECIMAL(10,2)", True, "Full retail price in INR"),
        ]),
        "plants": ("Plants as set up in SAP, with their company code.", [
            ("plant_id", "STRING", False, "Plant code"),
            ("company_code", "STRING", True, "Legal entity"),
            ("region", "STRING", True, "Sales region"),
        ]),
        "suppliers": ("Vendors that make or ship goods.", [
            ("supplier_id", "STRING", False, "SAP vendor number"),
            ("name", "STRING", True, "Supplier name"),
            ("country", "STRING", True, "Country of production"),
            ("lead_time_days", "INT", True, "Agreed days from order to delivery"),
            ("is_active", "BOOLEAN", True, "Still buying from them"),
        ]),
        "colour_codes": ("Colour codes and their display names.", [
            ("colour_code", "STRING", False, "Code"),
            ("colour_name", "STRING", True, "Name shown to customers"),
        ]),
        "size_grid": ("Sizes per category and their sort order.", [
            ("size_code", "STRING", False, "Size code"),
            ("category", "STRING", False, "Category the size applies to"),
            ("sort_order", "INT", True, "Order on the shelf and the website"),
        ]),
    },
    "salesforce_crm": {
        "accounts": ("Business customers and wholesale partners from Salesforce.", [
            ("account_id", "STRING", False, "Salesforce account id"),
            ("name", "STRING", True, "Account name"),
            ("segment", "STRING", True, "Wholesale, franchise or marketplace"),
            ("country", "STRING", True, "Country"),
            ("owner_email", "STRING", True, "Account manager"),
            ("created_at", "TIMESTAMP", True, "When the account was created"),
        ]),
        "contacts": ("People at accounts, and retail loyalty members.", [
            ("contact_id", "STRING", False, "Salesforce contact id"),
            ("account_id", "STRING", True, "Account they belong to"),
            ("email", "STRING", True, "Email address"),
            ("loyalty_tier", "STRING", True, "Bronze, silver or gold"),
            ("opted_in", "BOOLEAN", True, "Agreed to marketing emails"),
        ]),
        "opportunities": ("Wholesale deals in progress.", [
            ("opportunity_id", "STRING", False, "Salesforce opportunity id"),
            ("account_id", "STRING", False, "Account"),
            ("stage", "STRING", True, "Pipeline stage"),
            ("amount", "DECIMAL(14,2)", True, "Expected value in INR"),
            ("close_date", "DATE", True, "Expected close"),
        ]),
        "cases": ("Customer service cases.", [
            ("case_id", "STRING", False, "Case number"),
            ("contact_id", "STRING", True, "Who raised it"),
            ("reason", "STRING", True, "Late delivery, sizing, quality, refund"),
            ("status", "STRING", True, "open or closed"),
            ("opened_at", "TIMESTAMP", True, "When it was opened"),
        ]),
        "campaigns": ("Marketing campaigns and their spend.", [
            ("campaign_id", "STRING", False, "Campaign id"),
            ("name", "STRING", True, "Campaign name"),
            ("channel", "STRING", True, "Email, social, search"),
            ("budget", "DECIMAL(14,2)", True, "Budget in INR"),
        ]),
    },
    "oracle_orders": {
        "sales_orders": ("Order headers from the Oracle order management system, all channels.", [
            ("order_id", "STRING", False, "Order number"),
            ("account_id", "STRING", True, "Wholesale account, empty for retail"),
            ("contact_id", "STRING", True, "Retail customer"),
            ("channel", "STRING", True, "store, web, marketplace or wholesale"),
            ("order_total", "DECIMAL(14,2)", True, "Order value in INR"),
            ("ordered_at", "TIMESTAMP", False, "When it was placed"),
            ("status", "STRING", True, "open, shipped, delivered or cancelled"),
        ]),
        "order_lines": ("One row per item on an order.", [
            ("order_id", "STRING", False, "Order"),
            ("line_no", "INT", False, "Line on the order"),
            ("material_id", "STRING", False, "Item ordered"),
            ("quantity", "INT", True, "Units"),
            ("unit_price", "DECIMAL(10,2)", True, "Price per unit in INR"),
            ("line_total", "DECIMAL(14,2)", True, "quantity x unit_price, less discounts"),
        ]),
        "shipments": ("Parcels and pallets shipped against orders.", [
            ("shipment_id", "STRING", False, "Shipment id"),
            ("order_id", "STRING", False, "Order shipped"),
            ("carrier", "STRING", True, "Carrier"),
            ("shipped_at", "TIMESTAMP", True, "When it left the warehouse"),
            ("delivered_at", "TIMESTAMP", True, "When it arrived"),
        ]),
        "returns": ("Returned items and why.", [
            ("return_id", "STRING", False, "Return id"),
            ("order_id", "STRING", False, "Original order"),
            ("material_id", "STRING", False, "Item returned"),
            ("reason", "STRING", True, "Too small, too big, faulty, changed mind"),
            ("refund_amount", "DECIMAL(10,2)", True, "Refunded in INR"),
        ]),
        "invoices": ("Invoices raised for orders.", [
            ("invoice_id", "STRING", False, "Invoice number"),
            ("order_id", "STRING", False, "Order billed"),
            ("amount", "DECIMAL(14,2)", True, "Amount in INR, tax included"),
            ("issued_on", "DATE", True, "Invoice date"),
            ("paid_on", "DATE", True, "Day it was paid"),
        ]),
    },
    "demand_planning": {
        "forecasts": ("Weekly demand forecast per material and region.", [
            ("material_id", "STRING", False, "Material"),
            ("region", "STRING", False, "Region"),
            ("week_start", "DATE", False, "Monday of the forecast week"),
            ("forecast_units", "INT", True, "Units expected to sell"),
            ("model_version", "STRING", True, "Forecast model that made it"),
        ]),
        "forecast_accuracy": ("Forecast against what actually sold, per week.", [
            ("material_id", "STRING", False, "Material"),
            ("week_start", "DATE", False, "Week"),
            ("forecast_units", "INT", True, "What was forecast"),
            ("actual_units", "INT", True, "What sold"),
            ("abs_error_pct", "DOUBLE", True, "Absolute error as % of actual"),
        ]),
        "safety_stock": ("Safety stock targets per material and plant.", [
            ("material_id", "STRING", False, "Material"),
            ("plant_id", "STRING", False, "Plant"),
            ("target_units", "INT", True, "Units to keep as a buffer"),
            ("service_level", "DOUBLE", True, "Target service level, e.g. 0.95"),
        ]),
        "replenishment_plan": ("Suggested purchase and transfer orders for the next 8 weeks.", [
            ("plan_id", "STRING", False, "Plan line"),
            ("material_id", "STRING", False, "Material"),
            ("plant_id", "STRING", False, "Plant to supply"),
            ("supplier_id", "STRING", True, "Supplier, when buying"),
            ("units", "INT", True, "Units to order"),
            ("needed_by", "DATE", True, "Date the stock is needed"),
        ]),
    },
    "finance_ledger": {
        "gl_entries": ("General ledger postings, one row per line.", [
            ("entry_id", "STRING", False, "Journal entry"),
            ("gl_account", "STRING", False, "Account posted to"),
            ("cost_centre", "STRING", True, "Cost centre"),
            ("amount", "DECIMAL(16,2)", True, "Amount in INR; credits negative"),
            ("posted_on", "DATE", False, "Posting date"),
        ]),
        "gl_accounts": ("Chart of accounts.", [
            ("gl_account", "STRING", False, "Account number"),
            ("name", "STRING", True, "Account name"),
            ("account_type", "STRING", True, "Revenue, cost, asset, liability"),
        ]),
        "cost_centres": ("Cost centres and who owns them.", [
            ("cost_centre", "STRING", False, "Cost centre code"),
            ("name", "STRING", True, "Name"),
            ("owner_email", "STRING", True, "Budget owner"),
        ]),
        "budgets": ("Monthly budget per account and cost centre.", [
            ("gl_account", "STRING", False, "Account"),
            ("cost_centre", "STRING", False, "Cost centre"),
            ("month", "DATE", False, "First day of the month"),
            ("budget_amount", "DECIMAL(16,2)", True, "Budget in INR"),
        ]),
    },
    "gold_supply": {
        "inventory_health": ("Stock, cover and risk per material and plant: the table behind the inventory dashboard.", [
            ("material_id", "STRING", False, "Material"),
            ("plant_id", "STRING", False, "Plant"),
            ("qty_available", "INT", True, "On hand minus reserved"),
            ("weeks_of_cover", "DOUBLE", True, "Available units / forecast weekly demand"),
            ("below_safety_stock", "BOOLEAN", True, "Available is under the safety stock target"),
            ("as_of", "DATE", False, "Day the numbers are for"),
        ]),
        "supplier_otif": ("On time, in full, per supplier and month.", [
            ("supplier_id", "STRING", False, "Supplier"),
            ("month", "DATE", False, "Month"),
            ("orders", "INT", True, "Purchase orders due"),
            ("on_time_in_full_pct", "DOUBLE", True, "Share delivered on time and complete"),
        ]),
        "stock_cover_by_style": ("Weeks of cover per style and region.", [
            ("style_id", "STRING", False, "Style"),
            ("region", "STRING", False, "Region"),
            ("weeks_of_cover", "DOUBLE", True, "Weeks the stock lasts at forecast demand"),
        ]),
    },
    "gold_customer": {
        "customer_360": ("One row per customer with orders, returns, cases and loyalty in one place.", [
            ("customer_id", "STRING", False, "Contact id from Salesforce"),
            ("loyalty_tier", "STRING", True, "Bronze, silver or gold"),
            ("orders_12m", "INT", True, "Orders in the last 12 months"),
            ("net_sales_12m", "DECIMAL(14,2)", True, "Sales less returns, last 12 months, INR"),
            ("return_rate", "DOUBLE", True, "Returned units / ordered units"),
            ("open_cases", "INT", True, "Service cases still open"),
        ]),
        "customer_lifetime_value": ("Predicted value of each customer over the next 3 years.", [
            ("customer_id", "STRING", False, "Customer"),
            ("predicted_clv", "DECIMAL(14,2)", True, "Predicted value in INR"),
            ("churn_risk", "DOUBLE", True, "Chance they stop buying in 12 months"),
        ]),
    },
}

REPORTS: dict[str, dict[str, str]] = {
    "reports": {
        "inventory_health_dashboard": "Power BI: stock, cover and items below safety stock, by plant and category.",
        "demand_vs_forecast": "Power BI: weekly forecast against actual sales, with accuracy by region.",
        "customer_360_overview": "Power BI: customer counts, loyalty mix, return rates and open cases.",
        "monthly_pnl": "Power BI: revenue, cost and margin against budget, per month.",
    },
}

_C = CATALOG
LINEAGE: list[tuple[str, str]] = [
    (f"{_C}.sap_inventory.stock_levels", f"{_C}.gold_supply.inventory_health"),
    (f"{_C}.demand_planning.forecasts", f"{_C}.gold_supply.inventory_health"),
    (f"{_C}.demand_planning.safety_stock", f"{_C}.gold_supply.inventory_health"),
    (f"{_C}.sap_master_data.materials", f"{_C}.gold_supply.inventory_health"),
    (f"{_C}.gold_supply.inventory_health", f"{_C}.gold_supply.stock_cover_by_style"),
    (f"{_C}.sap_master_data.styles", f"{_C}.gold_supply.stock_cover_by_style"),
    (f"{_C}.gold_supply.inventory_health", f"{_C}.reports.inventory_health_dashboard"),
    (f"{_C}.sap_inventory.goods_movements", f"{_C}.gold_supply.supplier_otif"),
    (f"{_C}.sap_master_data.suppliers", f"{_C}.gold_supply.supplier_otif"),
    (f"{_C}.oracle_orders.order_lines", f"{_C}.demand_planning.forecast_accuracy"),
    (f"{_C}.demand_planning.forecasts", f"{_C}.demand_planning.forecast_accuracy"),
    (f"{_C}.demand_planning.forecast_accuracy", f"{_C}.reports.demand_vs_forecast"),
    (f"{_C}.salesforce_crm.contacts", f"{_C}.gold_customer.customer_360"),
    (f"{_C}.oracle_orders.sales_orders", f"{_C}.gold_customer.customer_360"),
    (f"{_C}.oracle_orders.returns", f"{_C}.gold_customer.customer_360"),
    (f"{_C}.salesforce_crm.cases", f"{_C}.gold_customer.customer_360"),
    (f"{_C}.gold_customer.customer_360", f"{_C}.gold_customer.customer_lifetime_value"),
    (f"{_C}.gold_customer.customer_360", f"{_C}.reports.customer_360_overview"),
    (f"{_C}.finance_ledger.gl_entries", f"{_C}.reports.monthly_pnl"),
    (f"{_C}.finance_ledger.budgets", f"{_C}.reports.monthly_pnl"),
    (f"{_C}.oracle_orders.invoices", f"{_C}.finance_ledger.gl_entries"),
]


# (source table, source column, target table, target column): columns worked out from differently named ones,
# for the sample column lineage
CALCULATED: list[tuple[str, str, str, str]] = [(f"{_C}.{st}", sc, f"{_C}.{tt}", tc) for st, sc, tt, tc in [
    ("sap_inventory.stock_levels", "qty_on_hand", "gold_supply.inventory_health", "qty_available"),
    ("sap_inventory.stock_levels", "qty_reserved", "gold_supply.inventory_health", "qty_available"),
    ("sap_inventory.stock_levels", "qty_on_hand", "gold_supply.inventory_health", "weeks_of_cover"),
    ("sap_inventory.stock_levels", "snapshot_date", "gold_supply.inventory_health", "as_of"),
    ("demand_planning.forecasts", "forecast_units", "gold_supply.inventory_health", "weeks_of_cover"),
    ("demand_planning.safety_stock", "target_units", "gold_supply.inventory_health", "below_safety_stock"),
    ("sap_inventory.goods_movements", "posted_at", "gold_supply.supplier_otif", "month"),
    ("sap_inventory.goods_movements", "quantity", "gold_supply.supplier_otif", "on_time_in_full_pct"),
    ("sap_inventory.goods_movements", "document_id", "gold_supply.supplier_otif", "orders"),
    ("sap_master_data.suppliers", "lead_time_days", "gold_supply.supplier_otif", "on_time_in_full_pct"),
    ("oracle_orders.order_lines", "quantity", "demand_planning.forecast_accuracy", "actual_units"),
    ("oracle_orders.order_lines", "quantity", "demand_planning.forecast_accuracy", "abs_error_pct"),
    ("demand_planning.forecasts", "forecast_units", "demand_planning.forecast_accuracy", "abs_error_pct"),
    ("salesforce_crm.contacts", "contact_id", "gold_customer.customer_360", "customer_id"),
    ("oracle_orders.sales_orders", "contact_id", "gold_customer.customer_360", "customer_id"),
    ("oracle_orders.sales_orders", "order_id", "gold_customer.customer_360", "orders_12m"),
    ("oracle_orders.sales_orders", "order_total", "gold_customer.customer_360", "net_sales_12m"),
    ("oracle_orders.returns", "refund_amount", "gold_customer.customer_360", "net_sales_12m"),
    ("oracle_orders.returns", "return_id", "gold_customer.customer_360", "return_rate"),
    ("salesforce_crm.cases", "case_id", "gold_customer.customer_360", "open_cases"),
    ("gold_customer.customer_360", "net_sales_12m", "gold_customer.customer_lifetime_value", "predicted_clv"),
    ("gold_customer.customer_360", "return_rate", "gold_customer.customer_lifetime_value", "churn_risk"),
    ("oracle_orders.invoices", "issued_on", "finance_ledger.gl_entries", "posted_on"),
]]
