from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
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

    def test_build_record_command_adds_twitch_auth_header_from_environment(self) -> None:
        client = StreamlinkClient()
        settings = AppSettings.from_dict({"twitch_auth_token_env": "TWITCH_TEST_TOKEN"})
        with patch.dict(os.environ, {"TWITCH_TEST_TOKEN": "secret-token"}), patch.object(
            client,
            "_resolve_executable",
            return_value="streamlink",
        ), patch.object(client, "supports_legacy_disable_ads", return_value=False):
            command = client.build_record_command("abc", "best", Path("out.ts"), settings)

        self.assertIn("--twitch-api-header", command)
        self.assertEqual(command[command.index("--twitch-api-header") + 1], "Authorization=OAuth secret-token")

    def test_youtube_record_command_does_not_receive_twitch_auth_header(self) -> None:
        client = StreamlinkClient()
        source = SourceConfig.from_dict({"target": "https://www.youtube.com/watch?v=AbC_DeF-123"})
        settings = AppSettings.from_dict({"twitch_auth_token_env": "TWITCH_TEST_TOKEN"})
        with patch.dict(os.environ, {"TWITCH_TEST_TOKEN": "secret-token"}), patch.object(
            client,
            "_resolve_executable",
            return_value="streamlink",
        ), patch.object(client, "supports_legacy_disable_ads", return_value=False):
            command = client.build_record_command(source, "best", Path("out.ts"), settings)

        self.assertNotIn("--twitch-api-header", command)

    def test_build_record_command_adds_proxy_for_twitch_by_default(self) -> None:
        client = StreamlinkClient()
        settings = AppSettings.from_dict(
            {
                "streamlink_proxy_enabled": True,
                "streamlink_proxy_url": "socks5h://user:pass@pl.example:1080",
            }
        )
        with patch.object(client, "_resolve_executable", return_value="streamlink"), patch.object(
            client,
            "supports_legacy_disable_ads",
            return_value=False,
        ):
            command = client.build_record_command("abc", "best", Path("out.ts"), settings)

        self.assertIn("--http-proxy", command)
        self.assertEqual(command[command.index("--http-proxy") + 1], "socks5h://user:pass@pl.example:1080")

    def test_build_record_command_skips_twitch_only_proxy_for_youtube(self) -> None:
        client = StreamlinkClient()
        source = SourceConfig.from_dict({"target": "https://www.youtube.com/watch?v=AbC_DeF-123"})
        settings = AppSettings.from_dict(
            {
                "streamlink_proxy_enabled": True,
                "streamlink_proxy_url": "socks5h://proxy.example:1080",
                "streamlink_proxy_apply_to": "twitch",
            }
        )
        with patch.object(client, "_resolve_executable", return_value="streamlink"), patch.object(
            client,
            "supports_legacy_disable_ads",
            return_value=False,
        ):
            command = client.build_record_command(source, "best", Path("out.ts"), settings)

        self.assertNotIn("--http-proxy", command)

    def test_build_record_command_adds_proxy_for_youtube_when_scope_is_all(self) -> None:
        client = StreamlinkClient()
        source = SourceConfig.from_dict({"target": "https://www.youtube.com/watch?v=AbC_DeF-123"})
        settings = AppSettings.from_dict(
            {
                "streamlink_proxy_enabled": True,
                "streamlink_proxy_url": "socks5h://proxy.example:1080",
                "streamlink_proxy_apply_to": "all",
            }
        )
        with patch.object(client, "_resolve_executable", return_value="streamlink"), patch.object(
            client,
            "supports_legacy_disable_ads",
            return_value=False,
        ):
            command = client.build_record_command(source, "best", Path("out.ts"), settings)

        self.assertIn("--http-proxy", command)

    def test_proxy_info_redacts_credentials(self) -> None:
        client = StreamlinkClient()
        settings = AppSettings.from_dict(
            {
                "streamlink_proxy_enabled": True,
                "streamlink_proxy_url": "socks5h://user:secret@proxy.example:1080",
            }
        )

        info = client.proxy_info(settings)

        self.assertTrue(info.configured)
        self.assertNotIn("secret", info.message)
        self.assertEqual(info.redacted_url, "socks5h://user:****@proxy.example:1080")

    def test_twitch_auth_info_uses_file_without_leaking_token(self) -> None:
        client = StreamlinkClient()
        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token.txt"
            token_path.write_text("secret-token", encoding="utf-8")
            settings = AppSettings.from_dict(
                {
                    "twitch_auth_token_env": "",
                    "twitch_auth_token_file": str(token_path),
                }
            )

            info = client.twitch_auth_info(settings)
            with patch.object(client, "_resolve_executable", return_value="streamlink"), patch.object(
                client,
                "supports_legacy_disable_ads",
                return_value=False,
            ):
                command = client.build_record_command("abc", "best", Path("out.ts"), settings)

        self.assertTrue(info.configured)
        self.assertEqual(info.source, "file")
        self.assertNotIn("secret-token", info.message)
        self.assertEqual(command[command.index("--twitch-api-header") + 1], "Authorization=OAuth secret-token")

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

    def test_resolve_executable_checks_python_user_scripts_folder(self) -> None:
        client = StreamlinkClient()
        with tempfile.TemporaryDirectory() as tmp:
            scripts = Path(tmp)
            streamlink_exe = scripts / "streamlink.exe"
            streamlink_exe.write_text("", encoding="utf-8")

            with patch("twitch_recorder.streamlink_client.shutil.which", return_value=None), patch(
                "twitch_recorder.streamlink_client.os.name",
                "nt",
            ), patch.object(client, "_python_script_dirs", return_value=[scripts]):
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

    def test_install_latest_streamlink_runs_pip_when_version_is_missing(self) -> None:
        client = StreamlinkClient()
        missing = DependencyInfo(False, "streamlink", None, "unavailable", False, "Missing.")
        installed = DependencyInfo(True, "streamlink", "streamlink 9.0.0", "automatic", False, "Ready.")
        completed = subprocess.CompletedProcess(
            [sys.executable, "-m", "pip"],
            0,
            stdout="Successfully installed streamlink",
            stderr="",
        )

        with patch.object(client, "dependency_info", side_effect=[missing, installed]), patch(
            "twitch_recorder.streamlink_client.subprocess.run",
            return_value=completed,
        ) as run:
            result = client.install_latest_streamlink(AppSettings())

        self.assertTrue(result.installed)
        self.assertEqual(result.version, "streamlink 9.0.0")
        command = run.call_args.args[0]
        self.assertEqual(command[:3], [sys.executable, "-m", "pip"])
        self.assertEqual(command[-2:], ["--upgrade", "streamlink"])

    def test_install_latest_streamlink_skips_when_version_exists(self) -> None:
        client = StreamlinkClient()
        installed = DependencyInfo(True, "streamlink", "streamlink 8.4.0", "automatic", False, "Ready.")

        with patch.object(client, "dependency_info", return_value=installed), patch(
            "twitch_recorder.streamlink_client.subprocess.run",
        ) as run:
            result = client.install_latest_streamlink(AppSettings())

        self.assertFalse(result.installed)
        self.assertEqual(result.version, "streamlink 8.4.0")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
