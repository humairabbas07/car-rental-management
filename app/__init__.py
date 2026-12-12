import hashlib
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


def _default_secret_key() -> str:
    env_key = (os.environ.get("FLASK_SECRET_KEY") or "").strip()
    if env_key:
        return env_key
    if os.environ.get("VERCEL"):
        seed = f"{os.environ.get('APP_PASSWORD', '')}|{os.environ.get('DATABASE_URL', '')}|rent-reminders"
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return secrets.token_hex(32)


def create_app(test_config: Optional[Dict[str, Any]] = None) -> Flask:
    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )
    default_sched = "false" if os.environ.get("VERCEL") else "true"
    app.config.from_mapping(
        SECRET_KEY=_default_secret_key(),
        DATABASE_PATH=os.environ.get("DATABASE_URL")
        or os.environ.get("DATABASE_PATH")
        or DEFAULT_DB_PATH,
        APP_PASSWORD=os.environ.get("APP_PASSWORD", ""),
        START_SCHEDULER=os.environ.get("START_SCHEDULER", default_sched).lower() in ("1", "true", "yes"),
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
