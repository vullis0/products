"""ASGI entrypoint for the patent drafting v2 backend."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv

from app.api import create_app
from app.config import AppConfig

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"
if ENV_PATH.is_file():
    load_dotenv(ENV_PATH)

app = create_app(AppConfig.from_env(PROJECT_ROOT))
