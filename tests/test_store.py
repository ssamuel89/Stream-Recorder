from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from twitch_recorder.store import AppStore


class StoreTest(unittest.TestCase):
    def test_add_update_remove_channel_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            store = AppStore(path)
            store.add_channel({"name": "Example"})
            store.update_channel("example", {"quality": "720p", "enabled": False})

            reloaded = AppStore(path)
            channel = reloaded.get_channel("example")
            self.assertIsNotNone(channel)
            assert channel is not None
            self.assertEqual(channel.quality, "720p")
            self.assertFalse(channel.enabled)

            reloaded.remove_channel("example")
            self.assertEqual(reloaded.list_channels(), [])

    def test_add_twitch_and_youtube_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            twitch = store.add_source({"target": "Example"})
            youtube = store.add_source({"target": "https://www.youtube.com/watch?v=AbC_DeF-123"})

            self.assertEqual(twitch.provider, "twitch")
            self.assertEqual(twitch.target, "example")
            self.assertEqual(youtube.provider, "youtube")
            self.assertEqual(youtube.target, "https://www.youtube.com/watch?v=AbC_DeF-123")
            self.assertIsNotNone(store.get_source(youtube.source_id))

    def test_duplicate_source_detection_uses_provider_and_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            store.add_source({"target": "https://youtu.be/AbC_DeF-123"})
            with self.assertRaises(ValueError):
                store.add_source({"target": "https://youtu.be/AbC_DeF-123"})

    def test_legacy_state_migrates_to_twitch_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                '{"version": 1, "channels": [{"name": "Example", "quality": "best"}]}',
                encoding="utf-8",
            )
            store = AppStore(path)
            source = store.list_sources()[0]
            self.assertEqual(source.provider, "twitch")
            self.assertEqual(source.target, "example")
            self.assertEqual(source.display_name, "example")

    def test_recording_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AppStore(Path(tmp) / "state.json")
            source = store.add_source({"target": "https://youtu.be/AbC_DeF-123"})
            recording_id = store.create_recording(source, Path(tmp) / "abc.ts", "best")
            store.finish_recording(
                recording_id,
                status="ended",
                size_bytes=123,
                exit_code=0,
                message="done",
            )
            recording = store.recent_recordings()[0]
            self.assertEqual(recording["status"], "ended")
            self.assertEqual(recording["size_bytes"], 123)
            self.assertEqual(recording["provider"], "youtube")
            self.assertEqual(recording["source_id"], source.source_id)

    def test_cleanup_recordings_removes_stale_entries_and_empty_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "recordings"
            root.mkdir()
            store = AppStore(Path(tmp) / "state.json")
            store.update_settings({"recordings_dir": str(root)})
            source = store.add_source({"name": "Example"})

            missing_id = store.create_recording(source, root / "missing.ts", "best")
            store.finish_recording(
                missing_id,
                status="ended",
                size_bytes=123,
                exit_code=0,
                message="done",
            )

            empty_failed = root / "empty-failed.ts"
            empty_failed.write_bytes(b"")
            empty_failed_id = store.create_recording(source, empty_failed, "best")
            store.finish_recording(
                empty_failed_id,
                status="error",
                size_bytes=0,
                exit_code=1,
                message="failed",
            )

            completed = root / "completed.ts"
            completed.write_bytes(b"ok")
            completed_id = store.create_recording(source, completed, "best")
            store.finish_recording(
                completed_id,
                status="ended",
                size_bytes=2,
                exit_code=0,
                message="done",
            )

            active_id = store.create_recording(source, root / "active.ts", "best")

            result = store.cleanup_recordings()

            self.assertEqual(result["removed_entries"], 2)
            self.assertEqual(result["deleted_files"], 1)
            self.assertFalse(empty_failed.exists())
            remaining_ids = {recording["id"] for recording in store.recent_recordings()}
            self.assertEqual(remaining_ids, {completed_id, active_id})
            self.assertTrue(completed.exists())


if __name__ == "__main__":
    unittest.main()
