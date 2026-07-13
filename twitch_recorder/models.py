from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import os
import re
from typing import Any
from urllib.parse import parse_qs, urlparse


TWITCH_CHANNEL_RE = re.compile(r"^[a-z0-9_]{3,25}$")
YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,128}$")
YOUTUBE_HANDLE_RE = re.compile(r"^@[A-Za-z0-9._-]{3,128}$")
YOUTUBE_CHANNEL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,128}$")
SUPPORTED_PROVIDERS = {"twitch", "youtube"}
SUPPORTED_PROXY_SCHEMES = {"http", "https", "socks4", "socks4a", "socks5", "socks5h"}
SUPPORTED_PROXY_SCOPES = {"twitch", "all"}
DEFAULT_TWITCH_TOKEN_ENV = "TWITCH_RECORDER_TWITCH_OAUTH_TOKEN"
ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_channel(value: str) -> str:
    raw = value.strip().lower()
    if not raw:
        raise ValueError("Channel name is required.")

    if raw.startswith("www.") or raw.startswith("twitch.tv/"):
        raw = f"https://{raw}"

    if "://" in raw:
        parsed = urlparse(raw)
        if not parsed.netloc.lower().endswith("twitch.tv"):
            raise ValueError("Only twitch.tv channel URLs are supported.")
        raw = parsed.path.strip("/").split("/", 1)[0]

    raw = raw.removeprefix("@").strip()
    if not TWITCH_CHANNEL_RE.match(raw):
        raise ValueError("Twitch channel names must be 3-25 letters, numbers, or underscores.")
    return raw


def normalize_youtube_url(value: str) -> str:
    raw = value.strip()
    if not raw:
        raise ValueError("YouTube URL is required.")

    lower = raw.lower()
    if lower.startswith(("www.youtube.com/", "youtube.com/", "m.youtube.com/", "youtu.be/")):
        raw = f"https://{raw}"

    parsed = urlparse(raw)
    host = parsed.netloc.lower()
    path = parsed.path.strip("/")
    segments = [segment for segment in path.split("/") if segment]

    if host in {"youtu.be", "www.youtu.be"}:
        video_id = segments[0] if segments else ""
        if not YOUTUBE_VIDEO_ID_RE.match(video_id):
            raise ValueError("YouTube short URLs must include a valid video id.")
        return f"https://youtu.be/{video_id}"

    if host not in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        raise ValueError("Only youtube.com and youtu.be URLs are supported for YouTube sources.")

    if path == "watch":
        video_id = parse_qs(parsed.query).get("v", [""])[0]
        if not YOUTUBE_VIDEO_ID_RE.match(video_id):
            raise ValueError("YouTube watch URLs must include a valid v= video id.")
        return f"https://www.youtube.com/watch?v={video_id}"

    if len(segments) == 2 and segments[0].startswith("@") and segments[1].lower() == "live":
        handle = segments[0]
        if not YOUTUBE_HANDLE_RE.match(handle):
            raise ValueError("YouTube live handle URLs must look like /@handle/live.")
        return f"https://www.youtube.com/{handle}/live"

    if len(segments) == 3 and segments[0].lower() == "channel" and segments[2].lower() == "live":
        channel_id = segments[1]
        if not YOUTUBE_CHANNEL_ID_RE.match(channel_id):
            raise ValueError("YouTube channel live URLs must include a valid channel id.")
        return f"https://www.youtube.com/channel/{channel_id}/live"

    raise ValueError(
        "Only YouTube live/watch URLs are supported: watch?v=, youtu.be, @handle/live, or channel/.../live."
    )


def infer_provider(value: str, explicit: str | None = None) -> str:
    if explicit:
        provider = explicit.strip().lower()
        if provider not in SUPPORTED_PROVIDERS:
            raise ValueError("Provider must be twitch or youtube.")
        return provider

    raw = value.strip().lower()
    if "youtu.be" in raw or "youtube.com" in raw:
        return "youtube"
    return "twitch"


def source_id_for(provider: str, target: str) -> str:
    provider = infer_provider(target, provider)
    if provider == "twitch":
        return f"twitch_{normalize_channel(target)}"
    digest = hashlib.sha256(f"{provider}\0{target}".encode("utf-8")).hexdigest()[:12]
    return f"{provider}_{digest}"


def default_display_name(provider: str, target: str) -> str:
    if provider == "twitch":
        return target

    parsed = urlparse(target)
    if parsed.netloc.lower() in {"youtu.be", "www.youtu.be"}:
        video_id = parsed.path.strip("/").split("/", 1)[0]
        return f"YouTube {video_id}"

    segments = [segment for segment in parsed.path.strip("/").split("/") if segment]
    if len(segments) == 2 and segments[0].startswith("@"):
        return f"YouTube {segments[0]}"
    if len(segments) == 3 and segments[0].lower() == "channel":
        return f"YouTube channel {segments[1]}"

    video_id = parse_qs(parsed.query).get("v", [""])[0]
    return f"YouTube {video_id or target}"


def safe_source_path(source: "SourceConfig") -> str:
    name = source.source_id or source_id_for(source.provider, source.target)
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", name).strip("._") or "source"


def clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def normalize_env_var_name(value: Any, default: str = "") -> str:
    raw = str(value or "").strip()
    if not raw:
        return default
    return raw if ENV_VAR_RE.match(raw) else ""


def normalize_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def normalize_proxy_scope(value: Any) -> str:
    raw = str(value or "twitch").strip().lower()
    return raw if raw in SUPPORTED_PROXY_SCOPES else "twitch"


def normalize_proxy_url(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""

    parsed = urlparse(raw)
    if parsed.scheme.lower() not in SUPPORTED_PROXY_SCHEMES or not parsed.netloc or not parsed.hostname:
        raise ValueError("Proxy URL must include a supported scheme and host.")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("Proxy URL port is invalid.") from exc
    return raw


def redact_url_credentials(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""

    parsed = urlparse(raw)
    if not parsed.username and parsed.password is None:
        return raw

    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    userinfo = parsed.username or ""
    if parsed.password is not None:
        userinfo = f"{userinfo}:****"
    netloc = f"{userinfo}@{host}" if userinfo else host
    return parsed._replace(netloc=netloc).geturl()


@dataclass
class SourceConfig:
    provider: str
    target: str
    display_name: str
    source_id: str
    quality: str = "best"
    enabled: bool = True
    check_interval_seconds: int = 120
    issue_retry_seconds: int = 30
    max_backoff_seconds: int = 900
    stable_recording_seconds: int = 300

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceConfig":
        raw_target = str(data.get("target") or data.get("name") or "").strip()
        provider = infer_provider(raw_target, str(data.get("provider") or "").strip() or None)
        if provider == "twitch":
            target = normalize_channel(raw_target)
        else:
            target = normalize_youtube_url(raw_target)

        source_id = str(data.get("source_id") or source_id_for(provider, target)).strip()
        display_name = str(data.get("display_name") or "").strip() or default_display_name(
            provider,
            target,
        )

        return cls(
            provider=provider,
            target=target,
            display_name=display_name,
            source_id=source_id,
            quality=str(data.get("quality") or "best").strip() or "best",
            enabled=bool(data.get("enabled", True)),
            check_interval_seconds=clamp_int(data.get("check_interval_seconds"), 120, 15, 3600),
            issue_retry_seconds=clamp_int(data.get("issue_retry_seconds"), 30, 5, 3600),
            max_backoff_seconds=clamp_int(data.get("max_backoff_seconds"), 900, 30, 86400),
            stable_recording_seconds=clamp_int(data.get("stable_recording_seconds"), 300, 30, 7200),
        )

    @property
    def name(self) -> str:
        return self.source_id

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.provider == "twitch":
            data["name"] = self.target
        return data


ChannelConfig = SourceConfig


@dataclass
class AppSettings:
    recordings_dir: str = "recordings"
    streamlink_path: str = "streamlink"
    streamlink_extra_args: list[str] = field(default_factory=list)
    recording_extension: str = "ts"
    probe_timeout_seconds: int = 35
    streamlink_ffmpeg_fout: str = ""
    streamlink_retry_open: int = 3
    streamlink_retry_streams: int = 10
    streamlink_retry_max: int = 3
    streamlink_stream_segment_attempts: int = 5
    streamlink_stream_segment_timeout_seconds: int = 30
    streamlink_stream_timeout_seconds: int = 300
    streamlink_hls_playlist_reload_attempts: int = 10
    streamlink_update_check_enabled: bool = True
    streamlink_update_check_interval_seconds: int = 86400
    streamlink_update_check_url: str = "https://pypi.org/pypi/streamlink/json"
    streamlink_auto_install_enabled: bool = True
    streamlink_proxy_enabled: bool = False
    streamlink_proxy_url: str = ""
    streamlink_proxy_apply_to: str = "twitch"
    twitch_auth_token_env: str = DEFAULT_TWITCH_TOKEN_ENV
    twitch_auth_token_file: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        extension = str(data.get("recording_extension") or "ts").strip().lstrip(".") or "ts"
        extra_args = data.get("streamlink_extra_args", [])
        if isinstance(extra_args, str):
            extra_args = [item.strip() for item in extra_args.splitlines() if item.strip()]
        if not isinstance(extra_args, list):
            extra_args = []
        default_token_env = normalize_env_var_name(
            os.environ.get("TWITCH_RECORDER_TWITCH_OAUTH_TOKEN_ENV"),
            DEFAULT_TWITCH_TOKEN_ENV,
        )
        if "twitch_auth_token_env" in data:
            token_env = normalize_env_var_name(data.get("twitch_auth_token_env"))
        else:
            token_env = default_token_env

        if "twitch_auth_token_file" in data:
            token_file = str(data.get("twitch_auth_token_file") or "").strip()
        else:
            token_file = str(os.environ.get("TWITCH_RECORDER_TWITCH_OAUTH_TOKEN_FILE") or "").strip()
        proxy_url = normalize_proxy_url(
            data.get("streamlink_proxy_url", os.environ.get("TWITCH_RECORDER_STREAMLINK_PROXY_URL", ""))
        )
        proxy_enabled_default = bool(proxy_url)
        proxy_enabled = normalize_bool(
            data.get(
                "streamlink_proxy_enabled",
                os.environ.get("TWITCH_RECORDER_STREAMLINK_PROXY_ENABLED"),
            ),
            proxy_enabled_default,
        )
        proxy_apply_to = normalize_proxy_scope(
            data.get(
                "streamlink_proxy_apply_to",
                os.environ.get("TWITCH_RECORDER_STREAMLINK_PROXY_APPLY_TO", "twitch"),
            )
        )

        return cls(
            recordings_dir=str(data.get("recordings_dir") or "recordings").strip() or "recordings",
            streamlink_path=str(data.get("streamlink_path") or "streamlink").strip() or "streamlink",
            streamlink_extra_args=[str(arg) for arg in extra_args],
            recording_extension=re.sub(r"[^a-zA-Z0-9]", "", extension)[:12] or "ts",
            probe_timeout_seconds=clamp_int(data.get("probe_timeout_seconds"), 35, 10, 180),
            streamlink_ffmpeg_fout=re.sub(
                r"[^a-zA-Z0-9_+.-]",
                "",
                str(data.get("streamlink_ffmpeg_fout") or "").strip(),
            )[:32],
            streamlink_retry_open=clamp_int(data.get("streamlink_retry_open"), 3, 0, 30),
            streamlink_retry_streams=clamp_int(data.get("streamlink_retry_streams"), 10, 0, 120),
            streamlink_retry_max=clamp_int(data.get("streamlink_retry_max"), 3, 0, 30),
            streamlink_stream_segment_attempts=clamp_int(
                data.get("streamlink_stream_segment_attempts"),
                5,
                1,
                30,
            ),
            streamlink_stream_segment_timeout_seconds=clamp_int(
                data.get("streamlink_stream_segment_timeout_seconds"),
                30,
                5,
                300,
            ),
            streamlink_stream_timeout_seconds=clamp_int(
                data.get("streamlink_stream_timeout_seconds"),
                300,
                30,
                1800,
            ),
            streamlink_hls_playlist_reload_attempts=clamp_int(
                data.get("streamlink_hls_playlist_reload_attempts"),
                10,
                1,
                120,
            ),
            streamlink_update_check_enabled=bool(data.get("streamlink_update_check_enabled", True)),
            streamlink_update_check_interval_seconds=clamp_int(
                data.get("streamlink_update_check_interval_seconds"),
                86400,
                3600,
                604800,
            ),
            streamlink_update_check_url=str(
                data.get("streamlink_update_check_url")
                or "https://pypi.org/pypi/streamlink/json"
            ).strip()
            or "https://pypi.org/pypi/streamlink/json",
            streamlink_auto_install_enabled=bool(data.get("streamlink_auto_install_enabled", True)),
            streamlink_proxy_enabled=proxy_enabled,
            streamlink_proxy_url=proxy_url,
            streamlink_proxy_apply_to=proxy_apply_to,
            twitch_auth_token_env=token_env,
            twitch_auth_token_file=token_file,
        )

    def to_dict(self, *, redact_secrets: bool = False) -> dict[str, Any]:
        data = asdict(self)
        if redact_secrets:
            data["streamlink_proxy_url"] = redact_url_credentials(self.streamlink_proxy_url)
        return data


def default_state() -> dict[str, Any]:
    return {
        "version": 2,
        "settings": AppSettings().to_dict(),
        "channels": [],
        "recordings": [],
        "events": [],
    }
