from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from twitch_recorder.manager import RecorderManager, RuntimeState
from twitch_recorder.models import SourceConfig
from twitch_recorder.store import AppStore


class FakeProcess:
    def __init__(self) -> None:
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode or 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class HangingProcess(FakeProcess):
    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired("streamlink", timeout)
        return self.returncode


class ManagerBackoffTest(unittest.TestCase):
    def test_backoff_is_capped(self) -> None:
        state = RuntimeState(channel="abc", backoff_seconds=900)
        channel = SourceConfig.from_dict(
            {"name": "abc", "issue_retry_seconds": 30, "max_backoff_seconds": 1000}
        )
        self.assertEqual(RecorderManager._next_backoff(state, channel), 1000)

    def test_initial_backoff_uses_retry_interval(self) -> None:
        state = RuntimeState(channel="abc")
        channel = SourceConfig.from_dict({"name": "abc", "issue_retry_seconds": 45})
        self.assertEqual(RecorderManager._next_backoff(state, channel), 45)

    def test_terminate_state_finishes_active_recording(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            source = store.add_channel({"name": "abc"})
            output_path = Path(tmp) / "abc.ts"
            output_path.write_bytes(b"12345")
            recording_id = store.create_recording(source, output_path, "best")
            manager = RecorderManager(store)
            process = FakeProcess()

            with manager._lock:
                manager._states[source.source_id] = RuntimeState(
                    channel=source.source_id,
                    status="recording",
                    process=process,  # type: ignore[arg-type]
                    recording_id=recording_id,
                    output_path=str(output_path),
                    started_at_monotonic=time.monotonic(),
                )

            manager._terminate_state(source.source_id, "test stop")

            state = manager._states[source.source_id]
            recording = store.recent_recordings()[0]
            self.assertTrue(process.terminated)
            self.assertIsNone(state.process)
            self.assertIsNone(state.recording_id)
            self.assertEqual(recording["status"], "stopped")
            self.assertEqual(recording["size_bytes"], 5)

    def test_terminate_process_kills_after_timeout(self) -> None:
        process = HangingProcess()

        RecorderManager._terminate_process(process)  # type: ignore[arg-type]

        self.assertTrue(process.terminated)
        self.assertTrue(process.killed)
        self.assertEqual(process.returncode, -9)

    def test_transient_exit_uses_exponential_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            source = store.add_channel({"name": "abc", "issue_retry_seconds": 30})
            manager = RecorderManager(store)
            with manager._lock:
                manager._states[source.source_id] = RuntimeState(
                    channel=source.source_id,
                    started_at_monotonic=time.monotonic() - 10,
                    backoff_seconds=30,
                )

            manager._handle_exit(source.source_id, 1, ["connection timed out"], 0, None)

            state = manager._states[source.source_id]
            self.assertEqual(state.status, "retrying")
            self.assertEqual(state.backoff_seconds, 60)
            self.assertEqual(state.restart_count, 1)

    def test_youtube_transient_exit_uses_same_backoff_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            source = store.add_source(
                {"target": "https://www.youtube.com/watch?v=AbC_DeF-123", "issue_retry_seconds": 30}
            )
            manager = RecorderManager(store)
            with manager._lock:
                manager._states[source.source_id] = RuntimeState(
                    channel=source.source_id,
                    started_at_monotonic=time.monotonic() - 10,
                    backoff_seconds=0,
                )

            manager._handle_exit(source.source_id, 1, ["network connection failed"], 0, None)

            state = manager._states[source.source_id]
            self.assertEqual(state.status, "retrying")
            self.assertEqual(state.backoff_seconds, 30)


if __name__ == "__main__":
    unittest.main()
