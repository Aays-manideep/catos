"""
"How do I use this table?": the name to paste, a first query to run, and a link to open it in its platform.

Each platform quotes names differently, so the name and query are written in that platform's own way:
  Databricks  `catalog`.`schema`.`table`       (backticks only when a part needs them)
  Snowflake   DB.SCHEMA.TABLE or "Mixed case"  (double quotes only when a part needs them)
  SQL Server  [db].[schema].[table]            (always brackets: always valid)
  PostgreSQL  "schema"."table"                 (the database is the connection, not part of the name)
  Power BI    'Table'                          (DAX, run in the semantic model)
  ADLS        a Databricks query over the files, when their format is one Spark reads
Nothing here runs a query: CatOS only shows the text.
"""

import re
from typing import Optional
from urllib.parse import quote

ROWS = 100
PLAIN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SNOWFLAKE_PLAIN = re.compile(r"^[A-Z_][A-Z0-9_$]*$")     # unquoted Snowflake names are stored upper case
POSTGRES_PLAIN = re.compile(r"^[a-z_][a-z0-9_$]*$")       # ...and Postgres ones lower case
FILE_READERS = {"delta": "delta", "parquet": "parquet", "csv": "csv", "json": "json", "avro": "avro", "orc": "orc"}
SQL_RESERVED = {"select", "from", "where", "table", "order", "group", "user", "date", "time", "default", "limit"}


def _backtick(part: str) -> str:
    if PLAIN.match(part) and part.lower() not in SQL_RESERVED:
        return part
    return "`" + part.replace("`", "``") + "`"


def _dquote(part: str, plain: re.Pattern) -> str:
    if plain.match(part) and part.lower() not in SQL_RESERVED:
        return part
    return '"' + part.replace('"', '""') + '"'


def _bracket(part: str) -> str:
    return "[" + part.replace("]", "]]") + "]"


def _databricks_link(host: Optional[str], parts: list[str]) -> Optional[str]:
    if not host:
        return None
    host = host.strip().rstrip("/")
    if not host.startswith("http"):
        host = "https://" + host
    if not host.startswith("https://"):
        return None
    return host + "/explore/data/" + "/".join(quote(p, safe="") for p in parts)


def how_to_use(table: dict, databricks_host: Optional[str] = None) -> dict:
    """{name, query, language, open_url, open_label} for one catalog table. Any of them may be None."""
    kind, asset = table.get("source_type"), (table.get("asset_type") or "").lower()
    c, s, t = table.get("container") or "", table.get("schema_name") or "", table.get("table_name") or ""
    location = table.get("location") or ""
    out: dict = {"name": table.get("full_name"), "query": None, "language": None, "open_url": None, "open_label": None}

    if kind in ("unity", "fake"):
        name = ".".join(_backtick(p) for p in (c, s, t))
        out.update(name=name, query=f"SELECT *\nFROM {name}\nLIMIT {ROWS}", language="Databricks SQL")
        if kind == "unity":
            out.update(open_url=_databricks_link(databricks_host, [c, s, t]), open_label="Open in Databricks")
    elif kind == "snowflake":
        name = ".".join(_dquote(p, SNOWFLAKE_PLAIN) for p in (c, s, t))
        out.update(name=name, query=f"SELECT *\nFROM {name}\nLIMIT {ROWS}", language="Snowflake SQL")
    elif kind == "sqlserver":
        name = ".".join(_bracket(p) for p in (c, s, t))
        out.update(name=name, query=f"SELECT TOP ({ROWS}) *\nFROM {name}", language="T-SQL")
    elif kind == "postgres":
        name = ".".join(_dquote(p, POSTGRES_PLAIN) for p in (s, t))
        out.update(name=name, query=f"-- connect to the {c} database\nSELECT *\nFROM {name}\nLIMIT {ROWS}",
                   language="PostgreSQL")
    elif kind == "powerbi":
        if asset != "report":
            name = "'" + t.replace("'", "''") + "'"
            out.update(name=name, query=f"EVALUATE\nTOPN({ROWS}, {name})", language="DAX")
        if location.startswith("https://"):
            out.update(open_url=location, open_label="Open in Power BI")
    elif kind == "adls":
        reader = FILE_READERS.get((table.get("format") or "").lower())
        if reader and location.startswith(("abfss://", "abfs://")):
            path = location.replace("`", "``")
            query = (f"SELECT *\nFROM delta.`{path}`\nLIMIT {ROWS}" if reader == "delta" else
                     f"SELECT *\nFROM read_files('{location.replace(chr(39), chr(39) * 2)}', format => '{reader}')\nLIMIT {ROWS}")
            out.update(query=query, language="Databricks SQL")
    if not out["open_url"] and location.startswith("https://") and kind not in ("unity", "fake"):
        out.update(open_url=location, open_label="Open in the source")
    return out
