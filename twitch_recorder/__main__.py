from __future__ import annotations

import argparse
import os
from pathlib import Path

from .server import run


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local Twitch Recorder dashboard.")
    parser.add_argument(
        "--host",
        default=os.environ.get("TWITCH_RECORDER_HOST", "127.0.0.1"),
        help="Host interface to bind.",
    )
    parser.add_argument(
        "--port",
        default=env_int("TWITCH_RECORDER_PORT", 8765),
        type=int,
        help="Port to listen on.",
    )
    parser.add_argument(
        "--data-dir",
        default=Path(os.environ.get("TWITCH_RECORDER_DATA_DIR", "data")),
        type=Path,
        help="Directory for app state.",
    )
    args = parser.parse_args()
    run(args.host, args.port, args.data_dir)


if __name__ == "__main__":
    main()
