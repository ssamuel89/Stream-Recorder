from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import threading
from typing import Any
from uuid import uuid4

from .models import AppSettings, SourceConfig, default_state, normalize_channel, utc_now_iso


class AppStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._state = self._load()

    def _load(self) -> dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            state = default_state()
            self._write_state(state)
            return state

        with self.path.open("r", encoding="utf-8") as handle:
            state = json.load(handle)

        merged = default_state()
        merged.update(state)
        merged["settings"] = AppSettings.from_dict(merged.get("settings", {})).to_dict()
        merged["channels"] = [
            SourceConfig.from_dict(source).to_dict()
            for source in merged.get("sources", merged.get("channels", []))
        ]
        merged["recordings"] = list(merged.get("recordings", []))
        merged["events"] = list(merged.get("events", []))
        merged["version"] = 2
        return merged

    def _write_state(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
            handle.write("\n")
        tmp_path.replace(self.path)

    def _save_locked(self) -> None:
        self._write_state(self._state)

    def _find_source_index_locked(self, identifier: str) -> int | None:
        raw = identifier.strip()
        twitch_target: str | None = None
        try:
            twitch_target = normalize_channel(raw)
        except ValueError:
            twitch_target = None

        for index, source in enumerate(self._state["channels"]):
            config = SourceConfig.from_dict(source)
            if raw in {config.source_id, config.target}:
                return index
            if config.provider == "twitch" and twitch_target and config.target == twitch_target:
                return index
        return None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._state)

    def get_settings(self) -> AppSettings:
        with self._lock:
            return AppSettings.from_dict(self._state.get("settings", {}))

    def update_settings(self, changes: dict[str, Any]) -> AppSettings:
        with self._lock:
            changes = dict(changes)
            if "****" in str(changes.get("streamlink_proxy_url", "")):
                changes.pop("streamlink_proxy_url", None)
            current = self.get_settings().to_dict()
            current.update(changes)
            settings = AppSettings.from_dict(current)
            self._state["settings"] = settings.to_dict()
            self._save_locked()
            return settings

    def list_sources(self) -> list[SourceConfig]:
        with self._lock:
            return [SourceConfig.from_dict(source) for source in self._state["channels"]]

    def get_source(self, identifier: str) -> SourceConfig | None:
        with self._lock:
            index = self._find_source_index_locked(identifier)
            if index is None:
                return None
            return SourceConfig.from_dict(self._state["channels"][index])

    def add_source(self, data: dict[str, Any]) -> SourceConfig:
        source = SourceConfig.from_dict(data)
        with self._lock:
            if any(
                SourceConfig.from_dict(existing).source_id == source.source_id
                for existing in self._state["channels"]
            ):
                raise ValueError(f"{source.display_name} is already being monitored.")
            self._state["channels"].append(source.to_dict())
            self.append_event(source, "info", "Source added.", save=False)
            self._save_locked()
            return source

    def update_source(self, identifier: str, changes: dict[str, Any]) -> SourceConfig:
        with self._lock:
            index = self._find_source_index_locked(identifier)
            if index is None:
                raise KeyError(f"{identifier} is not being monitored.")
            current = self._state["channels"][index].copy()
            target_changed = any(key in changes for key in ("provider", "target", "name"))
            current.update(changes)
            current["provider"] = current.get("provider") or "twitch"
            current["target"] = current.get("target") or current.get("name")
            if target_changed:
                current.pop("source_id", None)
            config = SourceConfig.from_dict(current)
            if any(
                other_index != index
                and SourceConfig.from_dict(existing).source_id == config.source_id
                for other_index, existing in enumerate(self._state["channels"])
            ):
                raise ValueError(f"{config.display_name} is already being monitored.")
            self._state["channels"][index] = config.to_dict()
            self.append_event(config, "info", "Source updated.", save=False)
            self._save_locked()
            return config

    def remove_source(self, identifier: str) -> None:
        with self._lock:
            index = self._find_source_index_locked(identifier)
            if index is None:
                raise KeyError(f"{identifier} is not being monitored.")
            source = SourceConfig.from_dict(self._state["channels"][index])
            del self._state["channels"][index]
            self.append_event(source, "info", "Source removed.", save=False)
            self._save_locked()

    def list_channels(self) -> list[SourceConfig]:
        return self.list_sources()

    def get_channel(self, name: str) -> SourceConfig | None:
        return self.get_source(name)

    def add_channel(self, data: dict[str, Any]) -> SourceConfig:
        legacy = dict(data)
        legacy["provider"] = "twitch"
        legacy["target"] = legacy.get("target") or legacy.get("name")
        return self.add_source(legacy)

    def update_channel(self, name: str, changes: dict[str, Any]) -> SourceConfig:
        legacy = dict(changes)
        if "target" in legacy or "name" in legacy:
            legacy["provider"] = "twitch"
        return self.update_source(name, legacy)

    def remove_channel(self, name: str) -> None:
        self.remove_source(name)

    def create_recording(
        self,
        source: SourceConfig | str,
        output_path: Path,
        quality: str,
    ) -> str:
        config = source if isinstance(source, SourceConfig) else SourceConfig.from_dict({"name": source})
        recording_id = uuid4().hex
        now = utc_now_iso()
        with self._lock:
            self._state["recordings"].insert(
                0,
                {
                    "id": recording_id,
                    "channel": config.display_name,
                    "source_id": config.source_id,
                    "provider": config.provider,
                    "target": config.target,
                    "display_name": config.display_name,
                    "quality": quality,
                    "path": str(output_path),
                    "started_at": now,
                    "stopped_at": None,
                    "status": "recording",
                    "exit_code": None,
                    "size_bytes": 0,
                    "message": "Recording started.",
                },
            )
            self._state["recordings"] = self._state["recordings"][:250]
            self._save_locked()
        return recording_id

    def finish_recording(
        self,
        recording_id: str,
        *,
        status: str,
        size_bytes: int,
        exit_code: int | None,
        message: str,
    ) -> None:
        with self._lock:
            for recording in self._state["recordings"]:
                if recording.get("id") == recording_id:
                    recording.update(
                        {
                            "stopped_at": utc_now_iso(),
                            "status": status,
                            "exit_code": exit_code,
                            "size_bytes": max(0, int(size_bytes)),
                            "message": message,
                        }
                    )
                    break
            self._save_locked()

    def recent_recordings(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return deepcopy(self._state["recordings"][:limit])

    def cleanup_recordings(self) -> dict[str, int]:
        with self._lock:
            kept: list[dict[str, Any]] = []
            removed_entries = 0
            deleted_files = 0
            errors = 0
            recordings_root = self._recordings_root_locked()

            for recording in self._state["recordings"]:
                if recording.get("status") == "recording":
                    kept.append(recording)
                    continue

                path = self._recording_file_path(recording.get("path"))
                if path is None or not path.exists():
                    removed_entries += 1
                    continue

                if self._is_cleanup_candidate(recording, path, recordings_root):
                    try:
                        path.unlink()
                    except OSError:
                        errors += 1
                        kept.append(recording)
                    else:
                        deleted_files += 1
                        removed_entries += 1
                    continue

                kept.append(recording)

            self._state["recordings"] = kept[:250]
            if removed_entries or deleted_files or errors:
                self.append_event(
                    None,
                    "info" if not errors else "warning",
                    "Recording cleanup completed.",
                    detail=(
                        f"Removed {removed_entries} stale entries, "
                        f"deleted {deleted_files} empty files, {errors} errors."
                    ),
                    save=False,
                )
            self._save_locked()
            return {
                "removed_entries": removed_entries,
                "deleted_files": deleted_files,
                "errors": errors,
                "kept_entries": len(self._state["recordings"]),
            }

    def _recordings_root_locked(self) -> Path:
        settings = AppSettings.from_dict(self._state.get("settings", {}))
        root = Path(settings.recordings_dir).expanduser()
        if not root.is_absolute():
            root = Path.cwd() / root
        return root.resolve(strict=False)

    def _recording_file_path(self, value: object) -> Path | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        return path.resolve(strict=False)

    def _is_cleanup_candidate(self, recording: dict[str, Any], path: Path, recordings_root: Path) -> bool:
        status = str(recording.get("status") or "").lower()
        if status not in {"error", "stopped"}:
            return False
        if not self._is_under_directory(path, recordings_root):
            return False
        try:
            return path.is_file() and path.stat().st_size == 0
        except OSError:
            return False

    def _is_under_directory(self, path: Path, directory: Path) -> bool:
        return path == directory or directory in path.parents

    def append_event(
        self,
        source: SourceConfig | str | None,
        level: str,
        message: str,
        *,
        detail: str | None = None,
        save: bool = True,
    ) -> None:
        with self._lock:
            if isinstance(source, SourceConfig):
                source_payload = {
                    "channel": source.display_name,
                    "source_id": source.source_id,
                    "provider": source.provider,
                    "target": source.target,
                    "display_name": source.display_name,
                }
            elif source:
                index = self._find_source_index_locked(source)
                if index is not None:
                    found = SourceConfig.from_dict(self._state["channels"][index])
                    source_payload = {
                        "channel": found.display_name,
                        "source_id": found.source_id,
                        "provider": found.provider,
                        "target": found.target,
                        "display_name": found.display_name,
                    }
                else:
                    source_payload = {"channel": source}
            else:
                source_payload = {"channel": None}

            event = {
                "id": uuid4().hex,
                **source_payload,
                "level": level,
                "message": message,
                "detail": detail,
                "created_at": utc_now_iso(),
            }
            self._state["events"].insert(0, event)
            self._state["events"] = self._state["events"][:300]
            if save:
                self._save_locked()
