from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from twitch_recorder.manager import RecorderManager
from twitch_recorder.server import RecorderHTTPServer, RecorderHandler
from twitch_recorder.store import AppStore


class ServerApiTest(unittest.TestCase):
    def test_sources_api_adds_youtube_source(self) -> None:
        with self._server() as base_url:
            payload = {"target": "https://www.youtube.com/watch?v=AbC_DeF-123"}
            response = self._json(base_url, "/api/sources", "POST", payload)

            self.assertEqual(response["provider"], "youtube")
            self.assertEqual(response["target"], "https://www.youtube.com/watch?v=AbC_DeF-123")
            self.assertTrue(response["source_id"].startswith("youtube_"))

    def test_channels_api_remains_twitch_alias(self) -> None:
        with self._server() as base_url:
            response = self._json(base_url, "/api/channels", "POST", {"name": "Example"})

            self.assertEqual(response["provider"], "twitch")
            self.assertEqual(response["target"], "example")
            self.assertEqual(response["name"], "example")

    def test_settings_api_updates_streamlink_options(self) -> None:
        with self._server() as base_url:
            response = self._json(
                base_url,
                "/api/settings",
                "PATCH",
                {
                    "streamlink_ffmpeg_fout": "mp4",
                    "streamlink_retry_open": 4,
                    "streamlink_stream_timeout_seconds": 240,
                    "streamlink_extra_args": ["--stream-sorting-excludes", "480p"],
                },
            )

            self.assertEqual(response["streamlink_ffmpeg_fout"], "mp4")
            self.assertEqual(response["streamlink_retry_open"], 4)
            self.assertEqual(response["streamlink_stream_timeout_seconds"], 240)
            self.assertEqual(response["streamlink_extra_args"], ["--stream-sorting-excludes", "480p"])

    def test_recordings_cleanup_api_returns_counts(self) -> None:
        with self._server() as base_url:
            response = self._json(base_url, "/api/recordings/cleanup", "POST", {})

            self.assertEqual(response["removed_entries"], 0)
            self.assertEqual(response["deleted_files"], 0)
            self.assertEqual(response["errors"], 0)

    def test_status_reports_twitch_auth_without_token_value(self) -> None:
        with patch.dict(os.environ, {"TWITCH_RECORDER_TWITCH_OAUTH_TOKEN": "secret-token"}):
            with self._server() as base_url:
                response = self._get_json(base_url, "/api/status")

        self.assertTrue(response["twitch_auth"]["configured"])
        self.assertEqual(response["twitch_auth"]["source"], "environment")
        self.assertNotIn("secret-token", json.dumps(response))

    def test_status_redacts_proxy_credentials(self) -> None:
        with self._server() as base_url:
            self._json(
                base_url,
                "/api/settings",
                "PATCH",
                {
                    "streamlink_proxy_enabled": True,
                    "streamlink_proxy_url": "socks5h://user:secret@proxy.example:1080",
                },
            )
            response = self._get_json(base_url, "/api/status")

        payload = json.dumps(response)
        self.assertIn("socks5h://user:****@proxy.example:1080", payload)
        self.assertNotIn("secret@proxy", payload)

    def _server(self) -> "_ServerContext":
        return _ServerContext()

    def _json(self, base_url: str, path: str, method: str, payload: dict[str, object]) -> dict[str, object]:
        request = Request(
            f"{base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method=method,
        )
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def _get_json(self, base_url: str, path: str) -> dict[str, object]:
        with urlopen(f"{base_url}{path}", timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))


class _ServerContext:
    def __enter__(self) -> str:
        self.temp_dir = tempfile.TemporaryDirectory()
        store = AppStore(Path(self.temp_dir.name) / "state.json")
        manager = RecorderManager(store)
        self.server = RecorderHTTPServer(("127.0.0.1", 0), RecorderHandler, manager)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
