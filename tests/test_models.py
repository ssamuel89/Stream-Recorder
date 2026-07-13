from __future__ import annotations

import unittest

from twitch_recorder.models import (
    AppSettings,
    ChannelConfig,
    SourceConfig,
    normalize_channel,
    normalize_proxy_url,
    normalize_youtube_url,
    redact_url_credentials,
)


class ModelsTest(unittest.TestCase):
    def test_normalize_channel_accepts_name_and_url(self) -> None:
        self.assertEqual(normalize_channel("Some_Channel"), "some_channel")
        self.assertEqual(normalize_channel("https://www.twitch.tv/Some_Channel?x=1"), "some_channel")

    def test_normalize_channel_rejects_bad_values(self) -> None:
        with self.assertRaises(ValueError):
            normalize_channel("https://example.com/not-twitch")
        with self.assertRaises(ValueError):
            normalize_channel("no spaces")

    def test_channel_config_clamps_intervals(self) -> None:
        config = ChannelConfig.from_dict({"name": "abc", "check_interval_seconds": 1})
        self.assertEqual(config.check_interval_seconds, 15)
        self.assertEqual(config.provider, "twitch")
        self.assertEqual(config.target, "abc")

    def test_settings_normalizes_extension(self) -> None:
        settings = AppSettings.from_dict({"recording_extension": ".mp4!"})
        self.assertEqual(settings.recording_extension, "mp4")

    def test_settings_clamps_update_check_interval(self) -> None:
        settings = AppSettings.from_dict({"streamlink_update_check_interval_seconds": 10})
        self.assertEqual(settings.streamlink_update_check_interval_seconds, 3600)

    def test_settings_enable_streamlink_auto_install_by_default(self) -> None:
        settings = AppSettings.from_dict({})
        self.assertTrue(settings.streamlink_auto_install_enabled)

    def test_settings_normalizes_streamlink_options(self) -> None:
        settings = AppSettings.from_dict(
            {
                "streamlink_ffmpeg_fout": "mp4;",
                "streamlink_retry_open": 99,
                "streamlink_stream_timeout_seconds": 1,
                "streamlink_extra_args": "--http-header X-Test=1\n--stream-sorting-excludes 480p",
            }
        )
        self.assertEqual(settings.streamlink_ffmpeg_fout, "mp4")
        self.assertEqual(settings.streamlink_retry_open, 30)
        self.assertEqual(settings.streamlink_stream_timeout_seconds, 30)
        self.assertEqual(
            settings.streamlink_extra_args,
            ["--http-header X-Test=1", "--stream-sorting-excludes 480p"],
        )

    def test_settings_normalizes_twitch_auth_pointers(self) -> None:
        settings = AppSettings.from_dict(
            {
                "twitch_auth_token_env": "BAD-NAME",
                "twitch_auth_token_file": " secrets/twitch-token ",
            }
        )
        self.assertEqual(settings.twitch_auth_token_env, "")
        self.assertEqual(settings.twitch_auth_token_file, "secrets/twitch-token")

    def test_settings_normalizes_proxy_options(self) -> None:
        settings = AppSettings.from_dict(
            {
                "streamlink_proxy_enabled": "true",
                "streamlink_proxy_apply_to": "all",
                "streamlink_proxy_url": "socks5h://user:pass@proxy.example:1080",
            }
        )

        self.assertTrue(settings.streamlink_proxy_enabled)
        self.assertEqual(settings.streamlink_proxy_apply_to, "all")
        self.assertEqual(settings.streamlink_proxy_url, "socks5h://user:pass@proxy.example:1080")
        self.assertEqual(
            settings.to_dict(redact_secrets=True)["streamlink_proxy_url"],
            "socks5h://user:****@proxy.example:1080",
        )

    def test_proxy_url_validation_rejects_unsupported_schemes(self) -> None:
        self.assertEqual(normalize_proxy_url("http://proxy.example:8080"), "http://proxy.example:8080")
        with self.assertRaises(ValueError):
            normalize_proxy_url("ftp://proxy.example")

    def test_redact_url_credentials_preserves_safe_proxy_url(self) -> None:
        self.assertEqual(redact_url_credentials("socks5h://proxy.example:1080"), "socks5h://proxy.example:1080")
        self.assertEqual(
            redact_url_credentials("socks5h://user:secret@proxy.example:1080"),
            "socks5h://user:****@proxy.example:1080",
        )

    def test_youtube_url_validation_accepts_supported_live_inputs(self) -> None:
        self.assertEqual(
            normalize_youtube_url("https://www.youtube.com/watch?v=AbC_DeF-123&feature=share"),
            "https://www.youtube.com/watch?v=AbC_DeF-123",
        )
        self.assertEqual(
            normalize_youtube_url("https://youtu.be/AbC_DeF-123"),
            "https://youtu.be/AbC_DeF-123",
        )
        self.assertEqual(
            normalize_youtube_url("https://www.youtube.com/@Some.Handle/live"),
            "https://www.youtube.com/@Some.Handle/live",
        )
        self.assertEqual(
            normalize_youtube_url("https://www.youtube.com/channel/UCAbC_DeF-123/live"),
            "https://www.youtube.com/channel/UCAbC_DeF-123/live",
        )

    def test_youtube_url_validation_rejects_unsupported_domains_and_vods(self) -> None:
        with self.assertRaises(ValueError):
            normalize_youtube_url("https://example.com/watch?v=AbC_DeF-123")
        with self.assertRaises(ValueError):
            normalize_youtube_url("https://www.youtube.com/shorts/AbC_DeF-123")

    def test_source_id_is_stable_and_safe(self) -> None:
        first = SourceConfig.from_dict({"target": "https://youtu.be/AbC_DeF-123"})
        second = SourceConfig.from_dict({"target": "https://youtu.be/AbC_DeF-123"})
        self.assertEqual(first.source_id, second.source_id)
        self.assertTrue(first.source_id.startswith("youtube_"))
        self.assertNotIn("/", first.source_id)


if __name__ == "__main__":
    unittest.main()
