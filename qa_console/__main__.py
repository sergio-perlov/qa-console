"""`python -m qa_console` / `qa-console`: run the dashboard (threaded, so live streams work)."""
import argparse

from . import create_app


def main() -> None:
    ap = argparse.ArgumentParser(description="QA Console")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--db", default=None, help="SQLite file (default: data/qa.db)")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()
    create_app(a.db).run(host=a.host, port=a.port, debug=a.debug, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
