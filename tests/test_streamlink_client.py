from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from twitch_recorder.models import AppSettings, SourceConfig
from twitch_recorder.streamlink_client import DependencyInfo, StreamlinkClient


class StreamlinkClientTest(unittest.TestCase):
    def test_build_record_command_adds_legacy_ad_flag_when_supported(self) -> None:
        client = StreamlinkClient()
        with patch.object(client, "_resolve_executable", return_value="streamlink"), patch.object(
            client, "supports_legacy_disable_ads", return_value=True
        ):
            command = client.build_record_command("abc", "best", Path("out.ts"), AppSettings())

        self.assertIn("--twitch-disable-ads", command)
        self.assertIn("--stream-timeout", command)
        self.assertEqual(command[-2:], ["https://www.twitch.tv/abc", "best"])

    def test_build_record_command_for_youtube_uses_url_without_twitch_ad_flag(self) -> None:
        client = StreamlinkClient()
        source = SourceConfig.from_dict({"target": "https://www.youtube.com/watch?v=AbC_DeF-123"})
        with patch.object(client, "_resolve_executable", return_value="streamlink"), patch.object(
            client, "supports_legacy_disable_ads", return_value=True
        ):
            command = client.build_record_command(source, "best", Path("out.ts"), AppSettings())

        self.assertNotIn("--twitch-disable-ads", command)
        self.assertEqual(command[-2:], ["https://www.youtube.com/watch?v=AbC_DeF-123", "best"])

    def test_build_record_command_uses_configured_streamlink_options(self) -> None:
        client = StreamlinkClient()
        settings = AppSettings.from_dict(
            {
                "streamlink_ffmpeg_fout": "mp4",
                "streamlink_retry_open": 7,
                "streamlink_retry_streams": 8,
                "streamlink_retry_max": 9,
                "streamlink_stream_segment_attempts": 6,
                "streamlink_stream_segment_timeout_seconds": 31,
                "streamlink_stream_timeout_seconds": 301,
                "streamlink_hls_playlist_reload_attempts": 11,
                "streamlink_extra_args": ["--stream-sorting-excludes", "480p"],
            }
        )
        with patch.object(client, "_resolve_executable", return_value="streamlink"), patch.object(
            client, "supports_legacy_disable_ads", return_value=False
        ):
            command = client.build_record_command("abc", "best", Path("out.ts"), settings)

        self.assertEqual(command[command.index("--retry-open") + 1], "7")
        self.assertEqual(command[command.index("--retry-streams") + 1], "8")
        self.assertEqual(command[command.index("--retry-max") + 1], "9")
        self.assertEqual(command[command.index("--stream-segment-attempts") + 1], "6")
        self.assertEqual(command[command.index("--stream-segment-timeout") + 1], "31")
        self.assertEqual(command[command.index("--stream-timeout") + 1], "301")
        self.assertEqual(command[command.index("--hls-playlist-reload-attempts") + 1], "11")
        self.assertEqual(command[command.index("--ffmpeg-fout") + 1], "mp4")
        self.assertIn("--stream-sorting-excludes", command)
        self.assertIn("480p", command)

    def test_classify_exit_detects_offline_and_transient(self) -> None:
        client = StreamlinkClient()
        offline = client.classify_exit(1, ["error: no playable streams found"])
        self.assertFalse(offline.retryable)
        self.assertEqual(offline.status, "offline")

        transient = client.classify_exit(1, ["connection timed out"])
        self.assertTrue(transient.retryable)
        self.assertEqual(transient.status, "issue")

    def test_resolve_executable_checks_active_python_folder(self) -> None:
        client = StreamlinkClient()
        with tempfile.TemporaryDirectory() as tmp:
            scripts = Path(tmp)
            python_exe = scripts / "python.exe"
            streamlink_exe = scripts / "streamlink.exe"
            python_exe.write_text("", encoding="utf-8")
            streamlink_exe.write_text("", encoding="utf-8")

            with patch("twitch_recorder.streamlink_client.shutil.which", return_value=None), patch(
                "twitch_recorder.streamlink_client.sys.executable", str(python_exe)
            ), patch("twitch_recorder.streamlink_client.os.name", "nt"):
                self.assertEqual(client._resolve_executable("streamlink"), str(streamlink_exe))

    def test_version_extraction_and_comparison(self) -> None:
        client = StreamlinkClient()
        self.assertEqual(client.extract_version("streamlink 8.4.0"), "8.4.0")
        self.assertTrue(client.is_newer_version("8.4.1", "8.4.0"))
        self.assertFalse(client.is_newer_version("8.4.0", "8.4.0"))
        self.assertFalse(client.is_newer_version("8.3.9", "8.4.0"))

    def test_check_for_update_reports_available_release(self) -> None:
        client = StreamlinkClient()
        with patch.object(
            client,
            "dependency_info",
            return_value=DependencyInfo(
                True,
                "streamlink",
                "streamlink 8.4.0",
                "automatic",
                False,
                "Ready.",
            ),
        ), patch.object(
            client,
            "_fetch_latest_streamlink_version",
            return_value=("8.4.1", "https://pypi.org/project/streamlink/"),
        ):
            result = client.check_for_update(AppSettings())

        self.assertEqual(result.current_version, "8.4.0")
        self.assertEqual(result.latest_version, "8.4.1")
        self.assertTrue(result.update_available)
        self.assertIsNone(result.error)

    def test_check_for_update_keeps_error_nonfatal(self) -> None:
        client = StreamlinkClient()
        with patch.object(
            client,
            "dependency_info",
            return_value=DependencyInfo(
                True,
                "streamlink",
                "streamlink 8.4.0",
                "automatic",
                False,
                "Ready.",
            ),
        ), patch.object(client, "_fetch_latest_streamlink_version", side_effect=OSError("offline")):
            result = client.check_for_update(AppSettings())

        self.assertFalse(result.update_available)
        self.assertIn("offline", result.error or "")


if __name__ == "__main__":
    unittest.main()
