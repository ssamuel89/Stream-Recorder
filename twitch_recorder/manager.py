from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Any
from uuid import uuid4

from .models import AppSettings, SourceConfig, safe_source_path, utc_now_iso
from .store import AppStore
from .streamlink_client import DependencyInfo, StreamlinkClient, StreamlinkInstallResult, StreamlinkUpdateResult


@dataclass
class RuntimeState:
    channel: str
    status: str = "waiting"
    message: str = "Waiting for next check."
    is_live: bool = False
    last_checked_at: str | None = None
    next_check_at: float = 0.0
    process: subprocess.Popen[str] | None = None
    recording_id: str | None = None
    output_path: str | None = None
    started_at_monotonic: float | None = None
    started_at: str | None = None
    stop_requested: bool = False
    checking: bool = False
    backoff_seconds: int = 0
    restart_count: int = 0
    exit_code: int | None = None
    size_bytes: int = 0
    log_tail: deque[str] = field(default_factory=lambda: deque(maxlen=40))

    def public(self) -> dict[str, Any]:
        return {
            "source_id": self.channel,
            "channel": self.channel,
            "status": self.status,
            "message": self.message,
            "is_live": self.is_live,
            "last_checked_at": self.last_checked_at,
            "next_check_at": self.next_check_iso(),
            "recording_id": self.recording_id,
            "output_path": self.output_path,
            "started_at": self.started_at,
            "backoff_seconds": self.backoff_seconds,
            "restart_count": self.restart_count,
            "exit_code": self.exit_code,
            "size_bytes": self.size_bytes,
            "log_tail": list(self.log_tail)[-12:],
        }

    def next_check_iso(self) -> str | None:
        if not self.next_check_at:
            return None
        remaining = self.next_check_at - time.monotonic()
        return f"{max(0, int(remaining))}s"


@dataclass
class StreamlinkUpdateState:
    status: str = "pending"
    message: str = "Waiting for first update check."
    current_version: str | None = None
    latest_version: str | None = None
    update_available: bool = False
    checked_at: str | None = None
    next_check_at: float = 0.0
    source: str = "https://pypi.org/pypi/streamlink/json"
    project_url: str = "https://pypi.org/project/streamlink/"
    error: str | None = None
    checking: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "update_available": self.update_available,
            "checked_at": self.checked_at,
            "next_check_at": self.next_check_iso(),
            "source": self.source,
            "project_url": self.project_url,
            "error": self.error,
        }

    def next_check_iso(self) -> str | None:
        if not self.next_check_at:
            return None
        remaining = self.next_check_at - time.monotonic()
        return f"{max(0, int(remaining))}s"


@dataclass
class StreamlinkInstallState:
    status: str = "pending"
    message: str = "Waiting to verify Streamlink."
    version: str | None = None
    checked_at: str | None = None
    error: str | None = None
    checking: bool = False
    attempted: bool = False

    def public(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "version": self.version,
            "checked_at": self.checked_at,
            "error": self.error,
            "checking": self.checking,
            "attempted": self.attempted,
        }


class RecorderManager:
    def __init__(self, store: AppStore, client: StreamlinkClient | None = None) -> None:
        self.store = store
        self.client = client or StreamlinkClient()
        self._lock = threading.RLock()
        self._states: dict[str, RuntimeState] = {}
        self._streamlink_update = StreamlinkUpdateState()
        self._streamlink_install = StreamlinkInstallState()
        self._running = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._running.is_set():
            return
        self._running.set()
        self._thread = threading.Thread(target=self._loop, name="recorder-manager", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running.clear()
        with self._lock:
            states = list(self._states.values())
        for state in states:
            self._terminate_state(state.channel, "Application shutting down.")
        if self._thread:
            self._thread.join(timeout=5)

    def snapshot(self) -> dict[str, Any]:
        sources = self.store.list_sources()
        settings = self.store.get_settings()
        dependency = self.client.dependency_info(settings)
        network_proxy = self.client.proxy_info(settings)
        twitch_auth = self.client.twitch_auth_info(settings)
        with self._lock:
            runtime = {name: state.public() for name, state in self._states.items()}
            streamlink_update = self._streamlink_update.public()
            streamlink_install = self._streamlink_install.public()

        rows = []
        for source in sources:
            rows.append({**source.to_dict(), "runtime": runtime.get(source.source_id)})

        return {
            "settings": settings.to_dict(redact_secrets=True),
            "dependency": dependency.__dict__,
            "network_proxy": network_proxy.__dict__,
            "twitch_auth": twitch_auth.__dict__,
            "streamlink_update": streamlink_update,
            "streamlink_install": streamlink_install,
            "sources": rows,
            "channels": rows,
            "recordings": self.store.recent_recordings(),
            "server_time": utc_now_iso(),
        }

    def force_check(self, source_id: str) -> None:
        source = self.store.get_source(source_id)
        if source is None:
            return
        with self._lock:
            state = self._states.setdefault(source.source_id, RuntimeState(channel=source.source_id))
            if state.process and state.process.poll() is None:
                state.message = "Already recording."
                return
            state.next_check_at = 0.0
            state.message = "Manual check queued."

    def stop_recording(self, source_id: str) -> None:
        source = self.store.get_source(source_id)
        if source:
            self._terminate_state(source.source_id, "Recording stopped from dashboard.")

    def force_streamlink_update_check(self) -> None:
        with self._lock:
            self._streamlink_update.next_check_at = 0.0
            self._streamlink_update.message = "Manual Streamlink update check queued."

    def forget_channel(self, source_id: str) -> None:
        source = self.store.get_source(source_id)
        normalized = source.source_id if source else source_id
        self._terminate_state(normalized, "Source removed.")
        with self._lock:
            self._states.pop(normalized, None)

    def _loop(self) -> None:
        while self._running.is_set():
            sources = {source.source_id: source for source in self.store.list_sources()}
            settings = self.store.get_settings()
            now = time.monotonic()
            due: list[SourceConfig] = []
            exits: list[tuple[str, int | None, list[str], int, str | None]] = []
            to_stop: list[tuple[str, str]] = []
            update_due = False
            install_due = False
            dependency = self.client.dependency_info(settings)

            with self._lock:
                for removed in set(self._states) - set(sources):
                    self._states.pop(removed, None)

                install_due = self._prepare_streamlink_auto_install(settings, dependency)
                install_blocked = install_due or self._streamlink_install.status == "installing"

                for source in sources.values():
                    state = self._states.setdefault(source.source_id, RuntimeState(channel=source.source_id))
                    self._refresh_size(state)

                    if state.process:
                        exit_code = state.process.poll()
                        if exit_code is None and not source.enabled:
                            state.stop_requested = True
                            state.status = "stopping"
                            state.message = "Monitoring disabled; stopping recording."
                            to_stop.append((source.source_id, state.message))
                            continue
                        if exit_code is None:
                            state.status = "recording"
                            state.is_live = True
                            continue
                        exits.append(
                            (
                                source.source_id,
                                exit_code,
                                list(state.log_tail),
                                state.size_bytes,
                                state.recording_id,
                            )
                        )
                        self._clear_process(state, exit_code)
                        continue

                    if not source.enabled:
                        state.status = "disabled"
                        state.message = "Monitoring disabled."
                        state.is_live = False
                        continue

                    if install_blocked:
                        state.status = "retrying"
                        state.message = "Waiting for Streamlink to install."
                        state.is_live = False
                        state.next_check_at = now + 5
                        continue

                    if not state.checking and now >= state.next_check_at:
                        state.checking = True
                        state.status = "checking"
                        state.message = "Checking live source."
                        due.append(source)

                if not install_blocked:
                    update_due = self._prepare_streamlink_update_check(settings, now)

            for source_id, reason in to_stop:
                self._terminate_state(source_id, reason)

            for source_id, exit_code, output, size, recording_id in exits:
                self._handle_exit(source_id, exit_code, output, size, recording_id)

            for source in due:
                thread = threading.Thread(
                    target=self._probe_and_record,
                    args=(source, settings),
                    name=f"probe-{source.source_id}",
                    daemon=True,
                )
                thread.start()

            if update_due:
                threading.Thread(
                    target=self._run_streamlink_update_check,
                    args=(settings,),
                    name="streamlink-update-check",
                    daemon=True,
                ).start()

            if install_due:
                threading.Thread(
                    target=self._run_streamlink_auto_install,
                    args=(settings,),
                    name="streamlink-auto-install",
                    daemon=True,
                ).start()

            time.sleep(1)

    def _probe_and_record(self, source: SourceConfig, settings: AppSettings) -> None:
        result = self.client.probe(source, source.quality, settings)
        now = time.monotonic()
        with self._lock:
            state = self._states.setdefault(source.source_id, RuntimeState(channel=source.source_id))
            state.checking = False
            state.last_checked_at = utc_now_iso()
            state.exit_code = result.exit_code

        latest = self.store.get_source(source.source_id)
        if latest is None or not latest.enabled:
            return

        if result.live:
            self._launch_recording(latest, settings)
            return

        with self._lock:
            state = self._states.setdefault(source.source_id, RuntimeState(channel=source.source_id))
            state.is_live = False
            if result.retryable:
                delay = self._next_backoff(state, latest)
                state.status = "retrying"
                state.message = result.message
                state.next_check_at = now + delay
                state.backoff_seconds = delay
            else:
                state.status = "waiting"
                state.message = "Source is offline."
                state.next_check_at = now + latest.check_interval_seconds
                state.backoff_seconds = 0

        level = "warning" if result.retryable else "info"
        self.store.append_event(source, level, result.message)

    def _launch_recording(self, source: SourceConfig, settings: AppSettings) -> None:
        with self._lock:
            existing = self._states.setdefault(source.source_id, RuntimeState(channel=source.source_id))
            if existing.process and existing.process.poll() is None:
                return

        output_path = self._recording_path(source, settings)
        recording_id = self.store.create_recording(source, output_path, source.quality)
        command = self.client.build_record_command(source, source.quality, output_path, settings)

        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                **self._subprocess_flags(),
            )
        except OSError as exc:
            self.store.finish_recording(
                recording_id,
                status="failed",
                size_bytes=0,
                exit_code=None,
                message=f"Could not start Streamlink: {exc}",
            )
            with self._lock:
                state = self._states.setdefault(source.source_id, RuntimeState(channel=source.source_id))
                delay = self._next_backoff(state, source)
                state.status = "retrying"
                state.message = f"Could not start Streamlink: {exc}"
                state.next_check_at = time.monotonic() + delay
                state.backoff_seconds = delay
                state.recording_id = None
                state.output_path = None
            return

        with self._lock:
            state = self._states.setdefault(source.source_id, RuntimeState(channel=source.source_id))
            state.status = "recording"
            state.message = "Recording live stream."
            state.is_live = True
            state.process = process
            state.recording_id = recording_id
            state.output_path = str(output_path)
            state.started_at_monotonic = time.monotonic()
            state.started_at = utc_now_iso()
            state.stop_requested = False
            state.backoff_seconds = 0
            state.exit_code = None
            state.log_tail.clear()

        self.store.append_event(source, "info", f"Recording started: {output_path}")
        threading.Thread(
            target=self._read_process_output,
            args=(source.source_id, process),
            name=f"log-{source.source_id}",
            daemon=True,
        ).start()

    def _handle_exit(
        self,
        source_id: str,
        exit_code: int | None,
        output: list[str],
        size_bytes: int,
        recording_id: str | None,
    ) -> None:
        source = self.store.get_source(source_id)
        if source is None:
            return

        classification = self.client.classify_exit(exit_code, output)
        now = time.monotonic()
        with self._lock:
            state = self._states.setdefault(source_id, RuntimeState(channel=source_id))
            stopped_by_user = state.stop_requested
            duration = 0.0
            if state.started_at_monotonic:
                duration = max(0.0, now - state.started_at_monotonic)

            if stopped_by_user:
                status = "waiting"
                message = "Recording stopped."
                delay = 10
                state.backoff_seconds = 0
            elif classification.retryable:
                if duration >= source.stable_recording_seconds:
                    state.backoff_seconds = 0
                delay = self._next_backoff(state, source)
                status = "retrying"
                message = classification.message
                state.restart_count += 1
                state.backoff_seconds = delay
            else:
                status = "waiting"
                message = classification.message
                delay = source.check_interval_seconds
                state.backoff_seconds = 0

            state.status = status
            state.message = message
            state.is_live = False
            state.next_check_at = now + delay
            state.stop_requested = False
            state.started_at_monotonic = None
            state.started_at = None

        if recording_id:
            final_status = "stopped" if stopped_by_user else classification.status
            self.store.finish_recording(
                recording_id,
                status=final_status,
                size_bytes=size_bytes,
                exit_code=exit_code,
                message=message,
            )
        level = "warning" if classification.retryable else "info"
        self.store.append_event(source, level, message)

    def _read_process_output(self, channel: str, process: subprocess.Popen[str]) -> None:
        if process.stdout is None:
            return
        try:
            for line in process.stdout:
                clean = line.strip()
                if not clean:
                    continue
                with self._lock:
                    state = self._states.get(channel)
                    if not state:
                        continue
                    state.log_tail.append(clean)
                    lower = clean.lower()
                    if "advertisement" in lower or "ad break" in lower:
                        state.message = "Ad break filtered; recording will resume after the gap."
        except (OSError, ValueError):
            return
        finally:
            try:
                process.stdout.close()
            except OSError:
                pass

    def _prepare_streamlink_update_check(self, settings: AppSettings, now: float) -> bool:
        update = self._streamlink_update
        update.source = settings.streamlink_update_check_url
        if not settings.streamlink_update_check_enabled:
            update.status = "disabled"
            update.message = "Automatic Streamlink update checks are disabled."
            update.next_check_at = 0.0
            update.checking = False
            return False

        if update.checking or now < update.next_check_at:
            return False

        update.checking = True
        update.status = "checking"
        update.message = "Checking for Streamlink updates."
        update.error = None
        return True

    def _prepare_streamlink_auto_install(
        self,
        settings: AppSettings,
        dependency: DependencyInfo,
    ) -> bool:
        install = self._streamlink_install
        if not settings.streamlink_auto_install_enabled:
            install.status = "disabled"
            install.message = "Automatic Streamlink install is disabled."
            install.checking = False
            return False

        if dependency.available and dependency.version:
            if not install.checking and install.status != "installed":
                install.status = "current"
                install.message = f"Streamlink is installed ({dependency.version})."
                install.version = dependency.version
                install.error = None
            return False

        if install.checking or install.attempted:
            return False

        install.checking = True
        install.attempted = True
        install.status = "installing"
        install.message = "Streamlink is missing; installing latest Streamlink with pip."
        install.error = None
        return True

    def _run_streamlink_auto_install(self, settings: AppSettings) -> None:
        result = self.client.install_latest_streamlink(settings)
        self._apply_streamlink_install_result(result)

    def _apply_streamlink_install_result(self, result: StreamlinkInstallResult) -> None:
        with self._lock:
            install = self._streamlink_install
            install.checking = False
            install.version = result.version
            install.checked_at = utc_now_iso()
            install.message = result.message
            install.error = result.error
            if result.error:
                install.status = "error"
            elif result.installed:
                install.status = "installed"
            else:
                install.status = "current"

    def _run_streamlink_update_check(self, settings: AppSettings) -> None:
        result = self.client.check_for_update(settings)
        self._apply_streamlink_update_result(result, settings)

    def _apply_streamlink_update_result(
        self,
        result: StreamlinkUpdateResult,
        settings: AppSettings,
    ) -> None:
        delay = settings.streamlink_update_check_interval_seconds
        if result.error:
            delay = min(delay, 3600)

        with self._lock:
            update = self._streamlink_update
            update.checking = False
            update.current_version = result.current_version
            update.latest_version = result.latest_version
            update.update_available = result.update_available
            update.checked_at = result.checked_at
            update.next_check_at = time.monotonic() + delay
            update.source = result.source
            update.project_url = result.project_url
            update.message = result.message
            update.error = result.error
            if result.error:
                update.status = "error"
            elif result.update_available:
                update.status = "update_available"
            else:
                update.status = "current"

    def _terminate_state(self, channel: str, reason: str) -> None:
        with self._lock:
            state = self._states.get(channel)
            if not state or not state.process:
                return
            state.stop_requested = True
            state.status = "stopping"
            state.message = reason
            process = state.process
        self._terminate_process(process)

        with self._lock:
            state = self._states.get(channel)
            if not state or state.process is not process:
                return
            exit_code = process.poll()
            self._refresh_size(state)
            output = list(state.log_tail)
            size_bytes = state.size_bytes
            recording_id = state.recording_id
            self._clear_process(state, exit_code)

        self._handle_exit(channel, exit_code, output, size_bytes, recording_id)

    @staticmethod
    def _terminate_process(process: subprocess.Popen[str]) -> None:
        if process.poll() is not None:
            return
        RecorderManager._signal_process_tree(process, force=False)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            RecorderManager._signal_process_tree(process, force=True)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    @staticmethod
    def _signal_process_tree(process: subprocess.Popen[str], *, force: bool) -> None:
        pid = getattr(process, "pid", None)
        if os.name == "nt":
            if force and pid:
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                        check=False,
                    )
                    return
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if not force and hasattr(signal, "CTRL_BREAK_EVENT"):
                try:
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                    return
                except (OSError, AttributeError, ValueError):
                    pass
            signal_method = process.kill if force else process.terminate
            signal_method()
            return

        if pid:
            try:
                os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
                return
            except ProcessLookupError:
                return
            except OSError:
                pass
        signal_method = process.kill if force else process.terminate
        signal_method()

    def _clear_process(self, state: RuntimeState, exit_code: int | None) -> None:
        state.exit_code = exit_code
        stdout = getattr(state.process, "stdout", None)
        if stdout:
            try:
                stdout.close()
            except OSError:
                pass
        state.process = None
        state.recording_id = None
        self._refresh_size(state)

    def _refresh_size(self, state: RuntimeState) -> None:
        if not state.output_path:
            state.size_bytes = 0
            return
        try:
            state.size_bytes = Path(state.output_path).stat().st_size
        except OSError:
            state.size_bytes = 0

    def _recording_path(self, source: SourceConfig, settings: AppSettings) -> Path:
        base = Path(settings.recordings_dir)
        date_part = time.strftime("%Y-%m-%d")
        stamp = time.strftime("%Y%m%d_%H%M%S")
        safe_name = safe_source_path(source)
        filename = f"{safe_name}_{stamp}_{uuid4().hex[:8]}.{settings.recording_extension}"
        path = base / source.provider / safe_name / date_part / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def _next_backoff(state: RuntimeState, channel: SourceConfig) -> int:
        previous = state.backoff_seconds or 0
        if previous <= 0:
            return channel.issue_retry_seconds
        return min(channel.max_backoff_seconds, max(channel.issue_retry_seconds, previous * 2))

    @staticmethod
    def _subprocess_flags() -> dict[str, Any]:
        if os.name == "nt":
            return {
                "creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            }
        return {"start_new_session": True}
