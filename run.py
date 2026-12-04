from __future__ import annotations

import argparse
import threading
import webbrowser

from price_tracker.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="PricePulse Multi-Site Price Tracker")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5055, help="Port to listen on (default: 5055)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open the browser")
    args = parser.parse_args()

    app = create_app(start_scheduler=True)
    url = f"http://{args.host}:{args.port}"
    print(f"PricePulse is running at {url}")

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    try:
        app.run(host=args.host, port=args.port, debug=False, use_reloader=False)
    finally:
        app.extensions["scheduler"].stop()


if __name__ == "__main__":
    main()
