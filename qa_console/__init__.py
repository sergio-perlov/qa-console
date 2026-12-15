"""QA Console: live test-management dashboard fed by JSON from test runs."""
from __future__ import annotations

import os
from pathlib import Path

from flask import Flask, render_template

from . import db

__version__ = "0.1.0"


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    db.init(db_path or os.environ.get("QA_CONSOLE_DB") or Path(__file__).resolve().parent.parent / "data" / "qa.db")

    from .api import bp
    app.register_blueprint(bp)

    @app.get("/")
    def index():
        return render_template("index.html", version=__version__)

    return app
