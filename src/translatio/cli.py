"""``translatio``: start the local server and open the interface in the browser."""

from __future__ import annotations

import argparse
import os
import socket
import threading
import webbrowser


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise SystemExit("no free port")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="translatio", description=__doc__)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--root", help="folder for the projects (overrides the setting for this run)")
    args = ap.parse_args(argv)

    import uvicorn

    from translatio import settings
    if args.root:
        settings.save({"root": os.path.abspath(args.root)})
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Translatio runs at {url}  (Ctrl+C ends it)")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run("translatio.app:app", host="127.0.0.1", port=port, log_level="warning")
    return 0
