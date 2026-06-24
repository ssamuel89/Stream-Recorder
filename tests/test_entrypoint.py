from __future__ import annotations

import unittest
from unittest.mock import patch

from twitch_recorder.__main__ import env_int


class EntrypointTest(unittest.TestCase):
    def test_env_int_reads_valid_integer(self) -> None:
        with patch.dict("os.environ", {"TWITCH_RECORDER_PORT": "9000"}):
            self.assertEqual(env_int("TWITCH_RECORDER_PORT", 8765), 9000)

    def test_env_int_uses_default_for_invalid_integer(self) -> None:
        with patch.dict("os.environ", {"TWITCH_RECORDER_PORT": "nope"}):
            self.assertEqual(env_int("TWITCH_RECORDER_PORT", 8765), 8765)


if __name__ == "__main__":
    unittest.main()
