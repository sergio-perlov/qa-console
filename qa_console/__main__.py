"""`python -m qa_console` / `qa-console`: run the dashboard (threaded, so live streams work)."""
import argparse
import os

from . import create_app


def main() -> None:
    ap = argparse.ArgumentParser(description="QA Console")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--db", default=None, help="SQLite file (default: data/qa.db)")
    ap.add_argument("--debug", action="store_true")
    a = ap.parse_args()
    # runs started from this console report back to this console, whatever port it listens on
    host = "127.0.0.1" if a.host in ("0.0.0.0", "::", "") else a.host
    os.environ["QA_CONSOLE_SELF_URL"] = f"http://{host}:{a.port}"
    create_app(a.db).run(host=a.host, port=a.port, debug=a.debug, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
