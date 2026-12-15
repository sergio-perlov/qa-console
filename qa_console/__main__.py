"""`python -m qa_console` / `qa-console`: run the dashboard (threaded, so live streams work)."""
import argparse
import os

from . import __version__, create_app, data_dir


def main(argv: list[str] | None = None) -> None:
    import sys
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["mcp"]:  # qa-console mcp: the MCP server a coding agent starts
        from .mcp import main as mcp_main
        return mcp_main(args[1:])
    if args[:1] == ["init-agent"]:  # qa-console init-agent [repo]: wire Claude Code to this console
        from .agent_setup import main as setup_main
        return setup_main(args[1:])
    argv = args
    ap = argparse.ArgumentParser(prog="qa-console", description="QA Console")
    ap.add_argument("--host", default=os.environ.get("QA_CONSOLE_HOST", "127.0.0.1"),
                    help="0.0.0.0 to accept connections from other machines (Docker does this)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("QA_CONSOLE_PORT", 5000)))
    ap.add_argument("--db", default=None, help="SQLite file (default: QA_CONSOLE_DB, else <data dir>/qa.db)")
    ap.add_argument("--demo", action="store_true",
                    help="seed a fresh demo database with two weeks of synthetic history and open it")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--version", action="version", version=f"qa-console {__version__}")
    a = ap.parse_args(argv)

    db_path = a.db
    if a.demo:
        from .demo import seed
        db_path = db_path or str(data_dir() / "demo.db")
        seed(db_path)
    # runs started from this console report back to this console, whatever port it listens on
    host = "127.0.0.1" if a.host in ("0.0.0.0", "::", "") else a.host
    os.environ["QA_CONSOLE_SELF_URL"] = f"http://{host}:{a.port}"
    app = create_app(db_path)
    print(f"QA Console {__version__}: http://{host}:{a.port}  (database: {db_path or 'default'})", flush=True)
    app.run(host=a.host, port=a.port, debug=a.debug, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
