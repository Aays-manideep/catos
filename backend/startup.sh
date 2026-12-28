#!/bin/bash
# App Service startup command: `bash startup.sh`
# App Service's built-in Python image doesn't include "ODBC Driver 18 for SQL Server", which the app needs
# to reach Azure SQL. Anything installed by hand is lost when the container restarts, so this script
# installs the driver (if missing) on every start, then starts the API.
set -e

if ! odbcinst -q -d -n "ODBC Driver 18 for SQL Server" >/dev/null 2>&1; then
  echo "startup: installing ODBC Driver 18 for SQL Server"
  . /etc/os-release   # gives VERSION_ID, e.g. 12 for Debian 12
  curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor --yes -o /usr/share/keyrings/microsoft-prod.gpg
  curl -fsSL "https://packages.microsoft.com/config/debian/${VERSION_ID}/prod.list" > /etc/apt/sources.list.d/mssql-release.list
  apt-get update -qq
  ACCEPT_EULA=Y apt-get install -y -qq msodbcsql18 unixodbc
  echo "startup: driver installed"
else
  echo "startup: ODBC Driver 18 already present"
fi

# App Service tells the app which port to listen on (8000 for Python unless changed).
exec python -m uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}"
