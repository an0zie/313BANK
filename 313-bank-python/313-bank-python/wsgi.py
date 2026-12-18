"""Entry point for a production web server:  gunicorn wsgi:app"""
from bank313 import create_app
from bank313.__main__ import _load_dotenv

_load_dotenv()      # local convenience only; real environment variables always win
app = create_app()
