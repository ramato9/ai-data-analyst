"""Start the app: python run.py [--port 8765] [--no-browser]. As a website for others: add --public --host 0.0.0.0"""
import argparse
import os
import socket
import threading
import time
import webbrowser

import uvicorn


def is_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def open_when_ready(url: str, port: int) -> None:
    for _ in range(240):
        if not is_free(port):
            webbrowser.open(url)
            return
        time.sleep(0.5)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--public", action="store_true", help="website mode: private space per visitor, risky tools off")
    p.add_argument("--host", default="127.0.0.1")
    a = p.parse_args()
    if a.public:
        os.environ["ANALYST_PUBLIC"] = "1"
    elif a.host not in ("127.0.0.1", "localhost"):
        p.error("--host needs --public: without it, anyone who can reach this computer could run code on it.")
    if not a.public:
        a.port = next((n for n in range(a.port, a.port + 20) if is_free(n)), a.port)
    url = f"http://localhost:{a.port}"
    if not a.no_browser:
        threading.Thread(target=open_when_ready, args=(url, a.port), daemon=True).start()
    print(f"\n  AI Data Analyst is starting at {url}\n  Press Ctrl+C to stop.\n")
    uvicorn.run("app.main:app", host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=2)
