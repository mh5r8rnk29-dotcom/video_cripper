"""起動方法: プロジェクト直下で python -m prototype_2"""
import argparse
import json
import mimetypes
import re
import sqlite3
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from . import library

STATIC = Path(__file__).parent / "static"
JOBS = library.Jobs()


def byte_range(header, size):
    """ブラウザのシーク用。終了位置は範囲に含める。"""
    if not header:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError
    left, right = match.groups()
    start = int(left) if left else max(0, size - int(right))
    end = min(int(right), size - 1) if left and right else size - 1
    if start > end:
        raise ValueError
    return start, end


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if str(args[1:2]).startswith("('5"):
            super().log_message(fmt, *args)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'; style-src 'self' 'unsafe-inline'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        super().end_headers()

    def send_bytes(self, data, mime, code=200, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def json(self, data, code=200):
        self.send_bytes(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", code)

    def video(self, path, download):
        with path.open("rb") as file:
            size = path.stat().st_size
            header = self.headers.get("Range")
            try:
                first, last = byte_range(header, size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206 if header else 200)
            self.send_header("Accept-Ranges", "bytes")
            if header:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            if download:
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(path.name))
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "video/mp4")
            remaining = last - first + 1
            self.send_header("Content-Length", str(remaining))
            self.end_headers()
            if self.command == "HEAD":
                return
            file.seek(first)
            while remaining:
                block = file.read(min(remaining, 256 * 1024))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def dispatch(self):
        host = self.headers.get("Host")
        if host not in {f"{name}:{self.server.server_port}" for name in ("127.0.0.1", "localhost")}:
            return self.json({"error": "ローカル専用です。"}, 403)
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if self.command == "POST":
            if self.headers.get("Origin") != f"http://{host}" or self.headers.get("X-ClipNote") != "1":
                return self.json({"error": "ブラウザから操作してください。"}, 403)
            size = int(self.headers.get("Content-Length", "0"))
            if url.path == "/api/upload":
                library.import_video(query.get("name", [""])[0], self.rfile, size)
                return self.json({"ok": True})
            if url.path == "/api/jobs" and 0 < size <= 1024 * 1024:
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("入力内容を確認してください。")
                JOBS.start(data.get("action"), data.get("ids"))
                return self.json(JOBS.state, 202)
        elif url.path in ("/", "/app.js", "/style.css", "/icons.svg"):
            file = STATIC / (url.path[1:] or "index.html")
            mime = {".js": "text/javascript", ".html": "text/html", ".css": "text/css",
                    ".svg": "image/svg+xml"}[file.suffix]
            return self.send_bytes(file.read_bytes(), mime + "; charset=utf-8")
        elif url.path == "/api/library":
            return self.json(library.library(query.get("q", [""])[0]))
        elif url.path == "/api/jobs":
            return self.json(JOBS.state)
        elif match := re.fullmatch(r"/(thumb|poster|wave|source|clip|download)/(\d+)", url.path):
            kind, key = match[1], int(match[2])
            if kind in ("thumb", "poster"):
                image = library.thumbnail(*library.media_info(key), large=kind == "poster")
                return self.send_bytes(image, "image/jpeg", cache="private, max-age=600")
            if kind == "wave":
                return self.json(library.waveform(*library.media_info(key)))
            _, path = library.resolve(key, saved=kind != "source")
            return self.video(path, kind == "download")
        self.json({"error": "見つかりません。"}, 404)

    def do_GET(self):
        try:
            self.dispatch()
        except (ConnectionError, TimeoutError):
            pass
        except FileNotFoundError as exc:
            self.json({"error": exc.strerror or str(exc)}, 404)
        except (ValueError, FileExistsError) as exc:
            self.json({"error": str(exc)}, 400)
        except (OSError, sqlite3.Error, ImportError) as exc:
            self.json({"error": str(exc)}, 500)

    do_HEAD = do_POST = do_GET


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        address = f"http://127.0.0.1:{server.server_port}/"
        print(f"ClipNote  {address}   Ctrl+C で終了", flush=True)
        if not args.no_browser:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
