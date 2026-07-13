from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import time
from typing import Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .models import AppSettings, SourceConfig, normalize_channel, redact_url_credentials, utc_now_iso


OFFLINE_MARKERS = (
    "no playable streams",
    "no streams found",
    "no streams available",
    "currently offline",
    "does not exist",
)

TRANSIENT_MARKERS = (
    "timeout",
    "timed out",
    "connection",
    "network",
    "failed to open",
    "could not open",
    "error while reading",
    "stream ended",
    "playlist reload",
)


@dataclass
class DependencyInfo:
    available: bool
    executable: str
    version: str | None
    ad_filtering_mode: str
    legacy_disable_ads_supported: bool
    message: str


@dataclass
class ProbeResult:
    live: bool
    retryable: bool
    message: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    missing_dependency: bool = False


@dataclass
class ExitClassification:
    status: str
    retryable: bool
    message: str


@dataclass
class StreamlinkUpdateResult:
    current_version: str | None
    latest_version: str | None
    update_available: bool
    checked_at: str
    source: str
    project_url: str
    message: str
    error: str | None = None


@dataclass
class StreamlinkInstallResult:
    installed: bool
    version: str | None
    message: str
    error: str | None = None
    output_tail: str = ""


@dataclass
class TwitchAuthInfo:
    configured: bool
    source: str
    label: str
    message: str
    error: str | None = None


@dataclass
class ProxyInfo:
    enabled: bool
    configured: bool
    apply_to: str
    redacted_url: str
    message: str


@dataclass
class _TwitchAuthResolution:
    token: str | None
    info: TwitchAuthInfo


class StreamlinkClient:
    def __init__(self) -> None:
        self._help_cache: dict[str, tuple[float, str]] = {}
        self._version_cache: dict[str, tuple[float, str | None, str | None]] = {}

    def dependency_info(self, settings: AppSettings) -> DependencyInfo:
        executable = self._resolve_executable(settings.streamlink_path)
        if not executable:
            return DependencyInfo(
                available=False,
                executable=settings.streamlink_path,
                version=None,
                ad_filtering_mode="unavailable",
                legacy_disable_ads_supported=False,
                message="Streamlink was not found on PATH.",
            )

        version, error = self._version(executable)
        legacy = self.supports_legacy_disable_ads(executable)
        mode = "legacy flag" if legacy else "automatic"
        message = "Ready."
        if error:
            message = error
        elif not legacy:
            message = "Ready. Current Streamlink Twitch ad filtering is automatic."

        return DependencyInfo(
            available=error is None,
            executable=executable,
            version=version,
            ad_filtering_mode=mode,
            legacy_disable_ads_supported=legacy,
            message=message,
        )

    def probe(self, source: SourceConfig | str, quality: str, settings: AppSettings) -> ProbeResult:
        source_config = self._coerce_source(source)
        executable = self._resolve_executable(settings.streamlink_path)
        if not executable:
            return ProbeResult(
                live=False,
                retryable=True,
                message="Streamlink was not found. Install requirements or update the executable path.",
                missing_dependency=True,
            )

        args = [
            executable,
            "--loglevel",
            "warning",
            "--stream-url",
            "--retry-open",
            "1",
            "--stream-timeout",
            "45",
            *self._proxy_args(source_config, settings),
            *self._provider_args(source_config, executable, settings),
            *settings.streamlink_extra_args,
            self.source_url(source_config),
            quality,
        ]
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=settings.probe_timeout_seconds,
                **self._subprocess_flags(),
            )
        except subprocess.TimeoutExpired as exc:
            return ProbeResult(
                live=False,
                retryable=True,
                message=f"Probe timed out after {settings.probe_timeout_seconds}s.",
                stdout=exc.stdout or "",
                stderr=exc.stderr or "",
            )
        except OSError as exc:
            return ProbeResult(
                live=False,
                retryable=True,
                message=f"Could not run Streamlink: {exc}",
                missing_dependency=True,
            )

        combined = f"{completed.stdout}\n{completed.stderr}".strip()
        if completed.returncode == 0 and completed.stdout.strip():
            return ProbeResult(
                live=True,
                retryable=False,
                message="Live stream found.",
                stdout=completed.stdout,
                stderr=completed.stderr,
                exit_code=completed.returncode,
            )

        lower = combined.lower()
        retryable = not any(marker in lower for marker in OFFLINE_MARKERS)
        message = combined.splitlines()[-1] if combined else "No stream URL returned."
        return ProbeResult(
            live=False,
            retryable=retryable,
            message=message,
            stdout=completed.stdout,
            stderr=completed.stderr,
            exit_code=completed.returncode,
        )

    def build_record_command(
        self,
        source: SourceConfig | str,
        quality: str,
        output_path: Path,
        settings: AppSettings,
    ) -> list[str]:
        source_config = self._coerce_source(source)
        executable = self._resolve_executable(settings.streamlink_path) or settings.streamlink_path
        return [
            executable,
            "--loglevel",
            "info",
            "--progress",
            "no",
            "--force",
            "--retry-open",
            str(settings.streamlink_retry_open),
            "--retry-streams",
            str(settings.streamlink_retry_streams),
            "--retry-max",
            str(settings.streamlink_retry_max),
            "--stream-segment-attempts",
            str(settings.streamlink_stream_segment_attempts),
            "--stream-segment-timeout",
            str(settings.streamlink_stream_segment_timeout_seconds),
            "--stream-timeout",
            str(settings.streamlink_stream_timeout_seconds),
            "--hls-playlist-reload-attempts",
            str(settings.streamlink_hls_playlist_reload_attempts),
            "--output",
            str(output_path),
            *self._ffmpeg_fout_args(settings),
            *self._proxy_args(source_config, settings),
            *self._provider_args(source_config, executable, settings),
            *settings.streamlink_extra_args,
            self.source_url(source_config),
            quality,
        ]

    def classify_exit(self, exit_code: int | None, recent_output: Sequence[str]) -> ExitClassification:
        text = "\n".join(recent_output).lower()
        if exit_code is None:
            return ExitClassification("stopped", False, "Recording process was stopped.")
        if any(marker in text for marker in OFFLINE_MARKERS):
            return ExitClassification("offline", False, "Source appears to be offline.")
        if exit_code == 0:
            return ExitClassification("ended", False, "Recording ended cleanly.")
        if any(marker in text for marker in TRANSIENT_MARKERS):
            return ExitClassification("issue", True, "Stream or network issue detected; retry scheduled.")
        return ExitClassification("error", True, f"Streamlink exited with code {exit_code}; retry scheduled.")

    def check_for_update(self, settings: AppSettings) -> StreamlinkUpdateResult:
        checked_at = utc_now_iso()
        source = settings.streamlink_update_check_url
        project_url = "https://pypi.org/project/streamlink/"
        dependency = self.dependency_info(settings)
        current_version = self.extract_version(dependency.version or dependency.executable)

        if not dependency.available:
            return StreamlinkUpdateResult(
                current_version=current_version,
                latest_version=None,
                update_available=False,
                checked_at=checked_at,
                source=source,
                project_url=project_url,
                message=dependency.message,
                error=dependency.message,
            )

        try:
            latest_version, project_url = self._fetch_latest_streamlink_version(source)
        except (OSError, ValueError, HTTPError, URLError) as exc:
            return StreamlinkUpdateResult(
                current_version=current_version,
                latest_version=None,
                update_available=False,
                checked_at=checked_at,
                source=source,
                project_url=project_url,
                message=f"Could not check for Streamlink updates: {exc}",
                error=str(exc),
            )

        if not current_version:
            return StreamlinkUpdateResult(
                current_version=None,
                latest_version=latest_version,
                update_available=False,
                checked_at=checked_at,
                source=source,
                project_url=project_url,
                message=f"Latest Streamlink release is {latest_version}; installed version could not be parsed.",
                error="Installed Streamlink version could not be parsed.",
            )

        update_available = self.is_newer_version(latest_version, current_version)
        if update_available:
            message = f"Streamlink {latest_version} is available; installed version is {current_version}."
        else:
            message = f"Streamlink is up to date ({current_version})."

        return StreamlinkUpdateResult(
            current_version=current_version,
            latest_version=latest_version,
            update_available=update_available,
            checked_at=checked_at,
            source=source,
            project_url=project_url,
            message=message,
        )

    def install_latest_streamlink(self, settings: AppSettings) -> StreamlinkInstallResult:
        before = self.dependency_info(settings)
        if before.available and before.version:
            return StreamlinkInstallResult(
                installed=False,
                version=before.version,
                message=f"Streamlink is already installed ({before.version}).",
            )

        command = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--upgrade",
            "streamlink",
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
                **self._subprocess_flags(),
            )
        except OSError as exc:
            return StreamlinkInstallResult(
                installed=False,
                version=None,
                message=f"Could not run pip to install Streamlink: {exc}",
                error=str(exc),
            )
        except subprocess.TimeoutExpired as exc:
            output = f"{exc.stdout or ''}\n{exc.stderr or ''}".strip()
            return StreamlinkInstallResult(
                installed=False,
                version=None,
                message="Timed out while installing Streamlink.",
                error="Streamlink install timed out.",
                output_tail=self._tail(output),
            )

        output = f"{completed.stdout}\n{completed.stderr}".strip()
        self._help_cache.clear()
        self._version_cache.clear()
        after = self.dependency_info(settings)
        if completed.returncode == 0 and after.available and after.version:
            return StreamlinkInstallResult(
                installed=True,
                version=after.version,
                message=f"Installed Streamlink ({after.version}).",
                output_tail=self._tail(output),
            )

        error = self._tail(output) or after.message
        return StreamlinkInstallResult(
            installed=False,
            version=after.version,
            message="Streamlink install completed but Streamlink still could not be verified.",
            error=error,
            output_tail=self._tail(output),
        )

    def twitch_auth_info(self, settings: AppSettings) -> TwitchAuthInfo:
        return self._resolve_twitch_auth(settings).info

    def proxy_info(self, settings: AppSettings) -> ProxyInfo:
        if not settings.streamlink_proxy_enabled:
            return ProxyInfo(
                enabled=False,
                configured=bool(settings.streamlink_proxy_url),
                apply_to=settings.streamlink_proxy_apply_to,
                redacted_url=redact_url_credentials(settings.streamlink_proxy_url),
                message="Streamlink proxy routing is disabled.",
            )
        if not settings.streamlink_proxy_url:
            return ProxyInfo(
                enabled=True,
                configured=False,
                apply_to=settings.streamlink_proxy_apply_to,
                redacted_url="",
                message="Streamlink proxy routing is enabled but no proxy URL is configured.",
            )
        scope = "Twitch sources" if settings.streamlink_proxy_apply_to == "twitch" else "all sources"
        return ProxyInfo(
            enabled=True,
            configured=True,
            apply_to=settings.streamlink_proxy_apply_to,
            redacted_url=redact_url_credentials(settings.streamlink_proxy_url),
            message=f"Routing {scope} through {redact_url_credentials(settings.streamlink_proxy_url)}.",
        )

    def supports_legacy_disable_ads(self, executable: str) -> bool:
        help_text = self._help(executable)
        return "--twitch-disable-ads" in help_text

    @staticmethod
    def extract_version(value: str | None) -> str | None:
        if not value:
            return None
        match = re.search(r"\d+(?:\.\d+)+(?:[a-zA-Z0-9.+-]*)?", value)
        return match.group(0) if match else None

    @classmethod
    def is_newer_version(cls, latest: str | None, current: str | None) -> bool:
        latest_parts = cls._numeric_version_parts(latest)
        current_parts = cls._numeric_version_parts(current)
        if not latest_parts or not current_parts:
            return False

        length = max(len(latest_parts), len(current_parts))
        latest_parts.extend([0] * (length - len(latest_parts)))
        current_parts.extend([0] * (length - len(current_parts)))
        return latest_parts > current_parts

    @staticmethod
    def channel_url(channel: str) -> str:
        return f"https://www.twitch.tv/{normalize_channel(channel)}"

    @staticmethod
    def source_url(source: SourceConfig) -> str:
        if source.provider == "twitch":
            return StreamlinkClient.channel_url(source.target)
        return source.target

    @staticmethod
    def _coerce_source(source: SourceConfig | str) -> SourceConfig:
        if isinstance(source, SourceConfig):
            return source
        return SourceConfig.from_dict({"provider": "twitch", "target": source})

    def _provider_args(self, source: SourceConfig, executable: str, settings: AppSettings) -> list[str]:
        if source.provider == "twitch":
            return [
                *self._legacy_ad_args(executable),
                *self._twitch_auth_args(settings),
            ]
        return []

    @staticmethod
    def _proxy_args(source: SourceConfig, settings: AppSettings) -> list[str]:
        if not settings.streamlink_proxy_enabled or not settings.streamlink_proxy_url:
            return []
        if settings.streamlink_proxy_apply_to == "twitch" and source.provider != "twitch":
            return []
        return ["--http-proxy", settings.streamlink_proxy_url]

    @staticmethod
    def _ffmpeg_fout_args(settings: AppSettings) -> list[str]:
        if settings.streamlink_ffmpeg_fout:
            return ["--ffmpeg-fout", settings.streamlink_ffmpeg_fout]
        return []

    def _legacy_ad_args(self, executable: str) -> list[str]:
        if self.supports_legacy_disable_ads(executable):
            return ["--twitch-disable-ads"]
        return []

    def _twitch_auth_args(self, settings: AppSettings) -> list[str]:
        auth = self._resolve_twitch_auth(settings)
        if not auth.token:
            return []
        return ["--twitch-api-header", self._twitch_authorization_header(auth.token)]

    def _resolve_twitch_auth(self, settings: AppSettings) -> _TwitchAuthResolution:
        env_name = settings.twitch_auth_token_env.strip()
        if env_name:
            token = os.environ.get(env_name, "").strip()
            if token:
                return _TwitchAuthResolution(
                    token=token,
                    info=TwitchAuthInfo(
                        configured=True,
                        source="environment",
                        label=env_name,
                        message=f"Twitch auth token loaded from environment variable {env_name}.",
                    ),
                )

        token_file = settings.twitch_auth_token_file.strip()
        if token_file:
            path = Path(token_file).expanduser()
            if not path.is_absolute():
                path = Path.cwd() / path
            try:
                token = path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                return _TwitchAuthResolution(
                    token=None,
                    info=TwitchAuthInfo(
                        configured=False,
                        source="file",
                        label=str(path),
                        message="Twitch auth token file could not be read.",
                        error=str(exc),
                    ),
                )
            if token:
                return _TwitchAuthResolution(
                    token=token,
                    info=TwitchAuthInfo(
                        configured=True,
                        source="file",
                        label=str(path),
                        message="Twitch auth token loaded from file.",
                    ),
                )
            return _TwitchAuthResolution(
                token=None,
                info=TwitchAuthInfo(
                    configured=False,
                    source="file",
                    label=str(path),
                    message="Twitch auth token file is empty.",
                    error="Token file is empty.",
                ),
            )

        message = "Twitch auth is not configured."
        if env_name:
            message = f"Twitch auth is not configured; environment variable {env_name} is not set."
        return _TwitchAuthResolution(
            token=None,
            info=TwitchAuthInfo(
                configured=False,
                source="none",
                label=env_name,
                message=message,
            ),
        )

    @staticmethod
    def _twitch_authorization_header(token: str) -> str:
        raw = token.strip()
        lower = raw.lower()
        if lower.startswith("authorization="):
            return raw
        if lower.startswith(("oauth ", "bearer ")):
            return f"Authorization={raw}"
        if lower.startswith("oauth:"):
            raw = raw.split(":", 1)[1].strip()
        return f"Authorization=OAuth {raw}"

    def _resolve_executable(self, executable: str) -> str | None:
        if os.path.isabs(executable) and Path(executable).exists():
            return executable
        resolved = shutil.which(executable)
        if resolved:
            return resolved

        suffix = ".exe" if os.name == "nt" else ""
        executable_name = Path(executable).name
        if suffix and not executable_name.lower().endswith(suffix):
            executable_name = f"{executable_name}{suffix}"

        for directory in self._python_script_dirs():
            candidate = directory / executable_name
            if candidate.exists():
                return str(candidate)
        return None

    @staticmethod
    def _python_script_dirs() -> list[Path]:
        directories = [Path(sys.executable).parent]
        schemes = ["nt_user", "posix_user"] if os.name == "nt" else ["posix_user", "nt_user"]
        for scheme in [None, *schemes]:
            try:
                raw = sysconfig.get_path("scripts", scheme=scheme) if scheme else sysconfig.get_path("scripts")
            except (KeyError, AttributeError):
                continue
            if raw:
                directories.append(Path(raw))

        unique: list[Path] = []
        seen: set[str] = set()
        for directory in directories:
            key = str(directory)
            if key not in seen:
                seen.add(key)
                unique.append(directory)
        return unique

    def _version(self, executable: str) -> tuple[str | None, str | None]:
        now = time.monotonic()
        cached = self._version_cache.get(executable)
        if cached and now - cached[0] < 60:
            return cached[1], cached[2]

        try:
            completed = subprocess.run(
                [executable, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                **self._subprocess_flags(),
            )
        except OSError as exc:
            result = (None, str(exc))
        except subprocess.TimeoutExpired:
            result = (None, "Timed out while checking Streamlink version.")
        else:
            output = (completed.stdout or completed.stderr).strip()
            result = (output or None, None if completed.returncode == 0 else output)

        self._version_cache[executable] = (now, result[0], result[1])
        return result

    def _help(self, executable: str) -> str:
        now = time.monotonic()
        cached = self._help_cache.get(executable)
        if cached and now - cached[0] < 300:
            return cached[1]

        try:
            completed = subprocess.run(
                [executable, "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                **self._subprocess_flags(),
            )
            text = f"{completed.stdout}\n{completed.stderr}"
        except (OSError, subprocess.TimeoutExpired):
            text = ""

        self._help_cache[executable] = (now, text)
        return text

    @staticmethod
    def _fetch_latest_streamlink_version(source: str) -> tuple[str, str]:
        request = Request(
            source,
            headers={
                "Accept": "application/json",
                "User-Agent": "TwitchRecorder/0.1 StreamlinkUpdateCheck",
            },
        )
        with urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))

        info = payload.get("info", {})
        latest = str(info.get("version") or "").strip()
        if not latest:
            raise ValueError("PyPI response did not include info.version.")
        project_url = str(info.get("package_url") or "https://pypi.org/project/streamlink/")
        return latest, project_url

    @staticmethod
    def _numeric_version_parts(value: str | None) -> list[int]:
        if not value:
            return []
        return [int(part) for part in re.findall(r"\d+", value)]

    @staticmethod
    def _tail(value: str, limit: int = 1200) -> str:
        text = value.strip()
        if len(text) <= limit:
            return text
        return text[-limit:]

    @staticmethod
    def _subprocess_flags() -> dict[str, int]:
        if os.name == "nt":
            return {"creationflags": subprocess.CREATE_NO_WINDOW}
        return {}
