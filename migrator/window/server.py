"""The small window: a local page served only to this computer.

A local page is used instead of a desktop toolkit because it needs nothing
extra installed and looks the same on Windows, macOS and Linux.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import claude_bridge
from ..package import InputProblem
from ..pipeline import STEPS, Cancelled, run

PAGE = Path(__file__).with_name("index.html")
IDLE_SECONDS = 180  # hidden windows are slowed to about one request a minute


class Job:
    """The one migration that can run at a time, and what it has said so far."""

    def __init__(self):
        self.lock = threading.Lock()
        self.events: list[dict] = []
        self.state = "idle"  # idle, running, done, failed, stopped
        self.stop = threading.Event()
        self.folders: set[str] = set()

    def emit(self, **event) -> None:
        with self.lock:
            self.events.append({"at": time.strftime("%H:%M:%S"), **event})
            if "result" in event:
                self.folders.add(event["result"]["folder"])

    def start(self, source: str, out: str, use_claude: bool) -> bool:
        with self.lock:
            if self.state == "running":
                return False
            self.state, self.events = "running", []
            self.stop.clear()
        threading.Thread(target=self.work, args=(source, out, use_claude), daemon=True).start()
        return True

    def work(self, source: str, out: str, use_claude: bool) -> None:
        try:
            run(source, out, self.emit, use_claude, self.stop.is_set)
            state = "done"
        except Cancelled:
            self.emit(level="warn", message="Stopped")
            state = "stopped"
        except InputProblem as e:
            self.emit(level="error", message=str(e))
            state = "failed"
        except Exception as e:  # show it in the window instead of dying silently
            self.emit(level="error", message=f"The migration stopped because of an unexpected error: {type(e).__name__}: {e}")
            state = "failed"
        with self.lock:
            self.state = state


def pick(kind: str) -> str | None:
    """Open the system's own file or folder chooser. None if there is none."""
    folder = kind != "file"
    if sys.platform == "win32":
        script = ("Add-Type -AssemblyName System.Windows.Forms;"
                  "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                  + ("$d=New-Object System.Windows.Forms.FolderBrowserDialog;if($d.ShowDialog() -eq 'OK'){$d.SelectedPath}"
                     if folder else
                     "$d=New-Object System.Windows.Forms.OpenFileDialog;$d.Filter='Tableau workbook|*.twb;*.twbx';if($d.ShowDialog() -eq 'OK'){$d.FileName}"))
        cmd = ["powershell", "-NoProfile", "-STA", "-Command", script]
    elif sys.platform == "darwin":
        cmd = ["osascript", "-e", f"POSIX path of (choose {'folder' if folder else 'file'})"]
    elif shutil.which("zenity"):
        cmd = ["zenity", "--file-selection"] + (["--directory"] if folder else ["--file-filter=Tableau workbook | *.twb *.twbx"])
    elif shutil.which("kdialog"):
        cmd = ["kdialog", "--getexistingdirectory" if folder else "--getopenfilename", str(Path.home())]
    else:
        return None
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip()


def open_folder(path: str) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_server(port: int = 0) -> tuple[ThreadingHTTPServer, str, Job]:
    token, job = secrets.token_urlsafe(24), Job()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def reply(self, body: dict, code: int = 200) -> None:
            self.send(code, json.dumps(body).encode(), "application/json")

        def local(self) -> bool:
            """Refuse other sites that point their name at this computer."""
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if self.path != f"/?key={token}" or not self.local():
                return self.send(404, b"Not found", "text/plain")
            self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")

        def do_POST(self):
            if not self.local() or not secrets.compare_digest(self.headers.get("X-Key", ""), token):
                return self.reply({"error": "not allowed"}, 403)
            self.server.last_seen = time.monotonic()
            size = int(self.headers.get("Content-Length") or 0)
            if size > 100_000:
                return self.reply({"error": "too large"}, 413)
            body = json.loads(self.rfile.read(size) or b"{}")
            if self.path == "/setup":
                return self.reply({"steps": STEPS, "claude": claude_bridge.find() is not None,
                                   "out": str(Path.home() / "Tableau to Power BI")})
            if self.path == "/pick":
                chosen = pick(body.get("kind", "folder"))
                return self.reply({"path": chosen, "available": chosen is not None})
            if self.path == "/start":
                ok = job.start(str(body.get("source", "")), str(body.get("out", "")), bool(body.get("claude")))
                return self.reply({"started": ok})
            if self.path == "/events":
                since = int(body.get("since", 0))
                with job.lock:
                    return self.reply({"state": job.state, "events": job.events[since:], "next": len(job.events)})
            if self.path == "/stop":
                job.stop.set()
                return self.reply({})
            if self.path == "/open":
                if body.get("folder") in job.folders:
                    open_folder(body["folder"])
                return self.reply({})
            self.reply({"error": "not found"}, 404)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.last_seen = time.monotonic()
    return server, f"http://127.0.0.1:{server.server_port}/?key={token}", job


def show(url: str) -> None:
    """Open as a small app window when Chrome or Edge is there, else in the browser."""
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge"):
        if exe := shutil.which(name):
            subprocess.Popen([exe, f"--app={url}", "--window-size=560,780"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    for path in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if Path(path).exists():
            subprocess.Popen([path, f"--app={url}", "--window-size=560,780"])
            return
    webbrowser.open(url)


def serve(open_window: bool = True) -> None:
    server, url, job = make_server()

    def watch():
        """Quit once the window has been closed for a while."""
        while True:
            time.sleep(5)
            if job.state != "running" and time.monotonic() - server.last_seen > IDLE_SECONDS:
                server.shutdown()
                return
    if open_window:
        threading.Thread(target=watch, daemon=True).start()
        show(url)
        print("The window is open. Close it when you are done.")
    else:
        print(url, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
