from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import time
import unittest

from twitch_recorder.manager import RecorderManager
from twitch_recorder.models import AppSettings
from twitch_recorder.store import AppStore
from twitch_recorder.streamlink_client import (
    DependencyInfo,
    ExitClassification,
    ProxyInfo,
    ProbeResult,
    StreamlinkInstallResult,
    StreamlinkUpdateResult,
    TwitchAuthInfo,
)


class FakeStreamlinkClient:
    def __init__(self) -> None:
        self.probe_count = 0
        self.update_count = 0
        self.install_count = 0

    def dependency_info(self, settings: AppSettings) -> DependencyInfo:
        return DependencyInfo(True, "fake-streamlink", "fake 1.0", "automatic", False, "Ready.")

    def twitch_auth_info(self, settings: AppSettings) -> TwitchAuthInfo:
        return TwitchAuthInfo(False, "none", "", "Twitch auth is not configured.")

    def proxy_info(self, settings: AppSettings) -> ProxyInfo:
        return ProxyInfo(False, False, "twitch", "", "Streamlink proxy routing is disabled.")

    def probe(self, channel: str, quality: str, settings: AppSettings) -> ProbeResult:
        self.probe_count += 1
        if self.probe_count == 1:
            return ProbeResult(live=False, retryable=False, message="No playable streams found.")
        return ProbeResult(live=True, retryable=False, message="Live stream found.")

    def build_record_command(
        self,
        channel: str,
        quality: str,
        output_path: Path,
        settings: AppSettings,
    ) -> list[str]:
        code = (
            "from pathlib import Path; "
            "import sys, time; "
            "Path(sys.argv[1]).write_bytes(b'recorded stream data'); "
            "time.sleep(0.05)"
        )
        return [sys.executable, "-c", code, str(output_path)]

    def classify_exit(self, exit_code: int | None, recent_output: list[str]) -> ExitClassification:
        return ExitClassification("ended", False, "Recording ended cleanly.")

    def check_for_update(self, settings: AppSettings) -> StreamlinkUpdateResult:
        self.update_count += 1
        return StreamlinkUpdateResult(
            current_version="1.0.0",
            latest_version="1.0.1",
            update_available=True,
            checked_at="2026-06-24T00:00:00+00:00",
            source=settings.streamlink_update_check_url,
            project_url="https://pypi.org/project/streamlink/",
            message="Streamlink 1.0.1 is available; installed version is 1.0.0.",
        )

    def install_latest_streamlink(self, settings: AppSettings) -> StreamlinkInstallResult:
        self.install_count += 1
        return StreamlinkInstallResult(False, "fake 1.0", "Streamlink is already installed.")


class MissingStreamlinkClient(FakeStreamlinkClient):
    def dependency_info(self, settings: AppSettings) -> DependencyInfo:
        if self.install_count:
            return DependencyInfo(True, "fake-streamlink", "fake 1.0", "automatic", False, "Ready.")
        return DependencyInfo(False, "streamlink", None, "unavailable", False, "Streamlink is missing.")

    def install_latest_streamlink(self, settings: AppSettings) -> StreamlinkInstallResult:
        self.install_count += 1
        return StreamlinkInstallResult(True, "fake 1.0", "Installed Streamlink (fake 1.0).")


class ManagerIntegrationTest(unittest.TestCase):
    def test_offline_channel_is_checked_then_recorded_when_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            store.update_settings({"recordings_dir": str(Path(tmp) / "recordings")})
            store.add_channel({"name": "abc", "quality": "best"})
            client = FakeStreamlinkClient()
            manager = RecorderManager(store, client)  # type: ignore[arg-type]

            try:
                manager.start()
                self._wait_until(lambda: client.probe_count >= 1)
                manager.force_check("abc")
                self._wait_until(lambda: bool(store.recent_recordings()))
                self._wait_until(lambda: store.recent_recordings()[0]["status"] == "ended")
            finally:
                manager.stop()

            recording = store.recent_recordings()[0]
            self.assertEqual(recording["channel"], "abc")
            self.assertEqual(recording["status"], "ended")
            self.assertGreater(recording["size_bytes"], 0)
            self.assertTrue(Path(recording["path"]).exists())

    def test_streamlink_update_check_runs_in_background(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            client = FakeStreamlinkClient()
            manager = RecorderManager(store, client)  # type: ignore[arg-type]

            try:
                manager.start()
                self._wait_until(lambda: client.update_count >= 1)
            finally:
                manager.stop()

            update = manager.snapshot()["streamlink_update"]
            self.assertEqual(update["status"], "update_available")
            self.assertEqual(update["current_version"], "1.0.0")
            self.assertEqual(update["latest_version"], "1.0.1")
            self.assertTrue(update["update_available"])

    def test_missing_streamlink_is_installed_automatically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            client = MissingStreamlinkClient()
            manager = RecorderManager(store, client)  # type: ignore[arg-type]

            try:
                manager.start()
                self._wait_until(lambda: client.install_count >= 1)
                self._wait_until(lambda: manager.snapshot()["streamlink_install"]["status"] == "installed")
            finally:
                manager.stop()

            install = manager.snapshot()["streamlink_install"]
            self.assertEqual(install["version"], "fake 1.0")
            self.assertEqual(client.install_count, 1)

    def test_youtube_source_is_checked_then_recorded_when_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            store.update_settings({"recordings_dir": str(Path(tmp) / "recordings")})
            source = store.add_source(
                {"target": "https://www.youtube.com/watch?v=AbC_DeF-123", "quality": "best"}
            )
            client = FakeStreamlinkClient()
            manager = RecorderManager(store, client)  # type: ignore[arg-type]

            try:
                manager.start()
                self._wait_until(lambda: client.probe_count >= 1)
                manager.force_check(source.source_id)
                self._wait_until(lambda: bool(store.recent_recordings()))
                self._wait_until(lambda: store.recent_recordings()[0]["status"] == "ended")
            finally:
                manager.stop()

            recording = store.recent_recordings()[0]
            self.assertEqual(recording["provider"], "youtube")
            self.assertEqual(recording["source_id"], source.source_id)
            self.assertEqual(recording["status"], "ended")
            self.assertGreater(recording["size_bytes"], 0)
            self.assertTrue(Path(recording["path"]).exists())

    def _wait_until(self, predicate: object, timeout: float = 5.0) -> None:
        assert callable(predicate)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        self.fail("Timed out waiting for recorder manager condition.")


if __name__ == "__main__":
    unittest.main()
