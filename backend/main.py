"""
App entry point. Run with:
    uvicorn main:app --reload
Then open:
    http://localhost:8000/        the admin page
    http://localhost:8000/docs    API docs

The app itself is built in app/main.py from the modules listed in MODULES (.env).
"""

from app.main import create_app

app = create_app()
