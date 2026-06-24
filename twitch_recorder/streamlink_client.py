from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .models import AppSettings, SourceConfig, normalize_channel, utc_now_iso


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
            *self._provider_args(source_config, executable),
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
            *self._provider_args(source_config, executable),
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

    def _provider_args(self, source: SourceConfig, executable: str) -> list[str]:
        if source.provider == "twitch":
            return self._legacy_ad_args(executable)
        return []

    @staticmethod
    def _ffmpeg_fout_args(settings: AppSettings) -> list[str]:
        if settings.streamlink_ffmpeg_fout:
            return ["--ffmpeg-fout", settings.streamlink_ffmpeg_fout]
        return []

    def _legacy_ad_args(self, executable: str) -> list[str]:
        if self.supports_legacy_disable_ads(executable):
            return ["--twitch-disable-ads"]
        return []

    def _resolve_executable(self, executable: str) -> str | None:
        if os.path.isabs(executable) and Path(executable).exists():
            return executable
        resolved = shutil.which(executable)
        if resolved:
            return resolved

        suffix = ".exe" if os.name == "nt" else ""
        sibling = Path(sys.executable).with_name(f"{executable}{suffix}")
        if sibling.exists():
            return str(sibling)
        return None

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
    def _subprocess_flags() -> dict[str, int]:
        if os.name == "nt":
            return {"creationflags": subprocess.CREATE_NO_WINDOW}
        return {}
