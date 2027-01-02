"""
App entry point. Run with:
    uvicorn main:app --reload
Then open:
    http://localhost:8000/        the admin page
    http://localhost:8000/docs    API docs

The app itself is built in app/main.py from the modules listed in MODULES (.env).
"""

import sys

if sys.version_info < (3, 11):      # older versions stop later with "unsupported operand type(s) for |", which says nothing
    sys.exit(f"CatOS needs Python 3.11 or newer; this is {sys.version.split()[0]}.\n"
             "Install it (winget install -e --id Python.Python.3.12), delete backend\\.venv and make it again:\n"
             "  py -3.12 -m venv .venv\n  .venv\\Scripts\\activate\n  pip install -r requirements.txt")

from app.main import create_app  # noqa: E402

app = create_app()
