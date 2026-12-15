"""QA Console: live test-management dashboard fed by JSON from test runs."""
from __future__ import annotations

import os
from pathlib import Path

from flask import Flask, render_template

from . import db

__version__ = "0.1.0"


def data_dir() -> Path:
    """Where the console keeps its databases when no path is given.

    A source checkout keeps them in ./data next to pyproject.toml, as before. An installed package
    (pipx, pip, Docker) must not write into site-packages: QA_CONSOLE_DATA, else the XDG data dir.
    """
    if os.environ.get("QA_CONSOLE_DATA"):
        return Path(os.environ["QA_CONSOLE_DATA"])
    repo = Path(__file__).resolve().parent.parent
    if (repo / "pyproject.toml").exists():
        return repo / "data"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "qa-console"


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    path = Path(db_path or os.environ.get("QA_CONSOLE_DB") or data_dir() / "qa.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    db.init(path)

    from .api import bp
    app.register_blueprint(bp)

    @app.get("/")
    def index():
        return render_template("index.html", version=__version__)

    return app
