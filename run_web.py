"""Launch the BiasChain interactive web simulation and visualizer."""

from __future__ import annotations

import argparse
import threading
import webbrowser

from web.server import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="BiasChain interactive P2P market web UI")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1; use 0.0.0.0 in Docker)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument("--open", action="store_true", help="Open browser automatically")
    args = parser.parse_args()

    server = serve(host=args.host, port=args.port)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"BiasChain Web Visualizer running at {url} (Ctrl+C to stop)", flush=True)
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web server.")
        server.server_close()


if __name__ == "__main__":
    main()
