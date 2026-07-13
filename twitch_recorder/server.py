from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import atexit
import json
from pathlib import Path
import signal
import threading
from typing import Any
from urllib.parse import unquote, urlparse

from .manager import RecorderManager
from .store import AppStore
from .streamlink_client import StreamlinkClient


STATIC_DIR = Path(__file__).with_name("static")


class RecorderHTTPServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], handler_class: type[BaseHTTPRequestHandler], manager: RecorderManager):
        super().__init__(server_address, handler_class)
        self.manager = manager


class RecorderHandler(BaseHTTPRequestHandler):
    server: RecorderHTTPServer

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            filename = path.removeprefix("/static/")
            self._send_static(filename)
            return
        if path == "/api/status":
            self._json(self.server.manager.snapshot())
            return
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_HEAD(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self._send_file_headers(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            filename = Path(path.removeprefix("/static/")).name
            content_type = "text/plain; charset=utf-8"
            if filename.endswith(".js"):
                content_type = "application/javascript; charset=utf-8"
            elif filename.endswith(".css"):
                content_type = "text/css; charset=utf-8"
            self._send_file_headers(STATIC_DIR / filename, content_type)
            return
        self.send_response(HTTPStatus.NOT_FOUND)
        self.end_headers()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/api/sources":
                data = self._read_json()
                source = self.server.manager.store.add_source(data)
                self.server.manager.force_check(source.source_id)
                self._json(source.to_dict(), HTTPStatus.CREATED)
                return

            if path == "/api/channels":
                data = self._read_json()
                source = self.server.manager.store.add_channel(data)
                self.server.manager.force_check(source.source_id)
                self._json(source.to_dict(), HTTPStatus.CREATED)
                return

            if path.startswith("/api/sources/") and path.endswith("/check"):
                source_id = self._source_from_path(path, "/api/sources/", suffix="/check")
                self.server.manager.force_check(source_id)
                self._json({"ok": True})
                return

            if path.startswith("/api/channels/") and path.endswith("/check"):
                source_id = self._source_from_path(path, "/api/channels/", suffix="/check")
                self.server.manager.force_check(source_id)
                self._json({"ok": True})
                return

            if path.startswith("/api/sources/") and path.endswith("/stop"):
                source_id = self._source_from_path(path, "/api/sources/", suffix="/stop")
                self.server.manager.stop_recording(source_id)
                self._json({"ok": True})
                return

            if path.startswith("/api/channels/") and path.endswith("/stop"):
                source_id = self._source_from_path(path, "/api/channels/", suffix="/stop")
                self.server.manager.stop_recording(source_id)
                self._json({"ok": True})
                return

            if path == "/api/streamlink/check-update":
                self.server.manager.force_streamlink_update_check()
                self._json({"ok": True})
                return

            if path == "/api/recordings/cleanup":
                result = self.server.manager.store.cleanup_recordings()
                self._json(result)
                return
        except (ValueError, KeyError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_PATCH(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/api/settings":
                settings = self.server.manager.store.update_settings(self._read_json())
                self._json(settings.to_dict(redact_secrets=True))
                return
            if path.startswith("/api/sources/"):
                source_id = self._source_from_path(path, "/api/sources/")
                updated = self.server.manager.store.update_source(source_id, self._read_json())
                self.server.manager.force_check(updated.source_id)
                self._json(updated.to_dict())
                return
            if path.startswith("/api/channels/"):
                source_id = self._source_from_path(path, "/api/channels/")
                updated = self.server.manager.store.update_channel(source_id, self._read_json())
                self.server.manager.force_check(updated.source_id)
                self._json(updated.to_dict())
                return
        except (ValueError, KeyError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        try:
            if path.startswith("/api/sources/"):
                source_id = self._source_from_path(path, "/api/sources/")
                self.server.manager.forget_channel(source_id)
                self.server.manager.store.remove_source(source_id)
                self._json({"ok": True})
                return
            if path.startswith("/api/channels/"):
                source_id = self._source_from_path(path, "/api/channels/")
                self.server.manager.forget_channel(source_id)
                self.server.manager.store.remove_channel(source_id)
                self._json({"ok": True})
                return
        except (ValueError, KeyError) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PATCH,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _source_from_path(self, path: str, prefix: str, suffix: str = "") -> str:
        raw = path.removeprefix(prefix)
        if suffix:
            raw = raw.removesuffix(suffix)
        return unquote(raw).strip("/")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def _send_static(self, filename: str) -> None:
        safe = Path(filename).name
        path = STATIC_DIR / safe
        content_type = "text/plain; charset=utf-8"
        if safe.endswith(".js"):
            content_type = "application/javascript; charset=utf-8"
        elif safe.endswith(".css"):
            content_type = "text/css; charset=utf-8"
        self._send_file(path, content_type)

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self._error(HTTPStatus.NOT_FOUND, "Not found.")
            return
        body = path.read_bytes()
        self._send_file_headers(path, content_type, length=len(body))
        self.wfile.write(body)

    def _send_file_headers(self, path: Path, content_type: str, length: int | None = None) -> None:
        if not path.exists():
            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()
            return
        if length is None:
            length = path.stat().st_size
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.end_headers()

    def _json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: HTTPStatus, message: str) -> None:
        self._json({"error": message}, status)


def run(host: str, port: int, data_dir: Path) -> None:
    store = AppStore(data_dir / "state.json")
    manager = RecorderManager(store, StreamlinkClient())
    manager.start()
    server = RecorderHTTPServer((host, port), RecorderHandler, manager)
    shutdown_once = threading.Event()

    def shutdown() -> None:
        if shutdown_once.is_set():
            return
        shutdown_once.set()
        manager.stop()
        server.shutdown()

    def handle_signal(signum: int, frame: Any) -> None:
        threading.Thread(target=shutdown, name=f"shutdown-signal-{signum}", daemon=True).start()

    previous_handlers = _install_signal_handlers(handle_signal)
    atexit.register(manager.stop)
    try:
        print(f"Live Stream Recorder running at http://{host}:{port}")
        server.serve_forever()
    finally:
        _restore_signal_handlers(previous_handlers)
        atexit.unregister(manager.stop)
        manager.stop()
        server.server_close()


def _install_signal_handlers(handler: Any) -> dict[int, Any]:
    previous: dict[int, Any] = {}
    signal_names = ["SIGINT", "SIGTERM", "SIGBREAK"]
    for name in signal_names:
        signum = getattr(signal, name, None)
        if signum is None:
            continue
        try:
            previous[signum] = signal.getsignal(signum)
            signal.signal(signum, handler)
        except (OSError, ValueError):
            previous.pop(signum, None)
    return previous


def _restore_signal_handlers(previous_handlers: dict[int, Any]) -> None:
    for signum, handler in previous_handlers.items():
        try:
            signal.signal(signum, handler)
        except (OSError, ValueError):
            pass
