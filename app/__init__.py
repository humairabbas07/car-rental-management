import os
import secrets
from datetime import timedelta
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from flask import Flask

from app import db
from app.config import DEFAULT_DB_PATH
from app.routes import bp
from app.scheduler_service import start_scheduler

load_dotenv()


def create_app(test_config: Optional[Dict[str, Any]] = None) -> Flask:
    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
        DATABASE_PATH=os.environ.get("DATABASE_URL")
        or os.environ.get("DATABASE_PATH")
        or DEFAULT_DB_PATH,
        APP_PASSWORD=os.environ.get("APP_PASSWORD", ""),
        START_SCHEDULER=os.environ.get("START_SCHEDULER", "true").lower() in ("1", "true", "yes"),
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )

    if test_config:
        app.config.update(test_config)

    db.init_db(db_path=app.config["DATABASE_PATH"])
    app.register_blueprint(bp)

    if app.config.get("START_SCHEDULER"):
        start_scheduler(db_path=app.config["DATABASE_PATH"], interval_seconds=30)

    return app
