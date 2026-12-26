"""Command line: serve (default), doctor, verify, config."""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import BusyError, __version__


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="busy-ledger-mcp", description="Read-only MCP server for BUSY accounting software")
    p.add_argument("command", nargs="?", default="serve", choices=("serve", "doctor", "verify", "config"),
                   help="serve: run for Claude (default). doctor: test the connection. verify: check the figures of a "
                        "company. config: print the block to paste into Claude Desktop's settings")
    p.add_argument("--demo", action="store_true", help="use made-up data instead of BUSY")
    p.add_argument("--company")
    p.add_argument("--fy")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)
    if a.demo:
        os.environ["BUSY_MODE"] = "demo"
    if a.command == "config":
        env = {k: ("<put the password here>" if "PASSWORD" in k else v) for k, v in sorted(os.environ.items()) if k.startswith("BUSY_")}
        env = env or {"BUSY_MODE": "access", "BUSY_DATA_DIR": r"C:\BusyWin\DATA", "BUSY_DB_PASSWORD": "<put the password here>"}
        print(json.dumps({"mcpServers": {"busy": {"command": sys.executable, "args": ["-m", "busy_ledger_mcp"], "env": env}}}, indent=2))
        return 0
    from . import server
    if a.command == "serve":
        server.mcp.run("stdio")
        return 0
    try:
        if a.command == "doctor":
            for c in server.TOOLS["list_companies"]()["companies"]:
                print(f"{c['company']}  {c['name']}  {', '.join(c['years'])}")
            out = server.TOOLS["connection_status"](a.company, a.fy)
        else:
            out = server.TOOLS["verify_books"](a.company, a.fy)
        print(json.dumps(server._tidy(out), indent=2, default=server._default, ensure_ascii=False))
        return 0
    except BusyError as e:
        print("Problem:", e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
