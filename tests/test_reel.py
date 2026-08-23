from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import shutil
import subprocess
import tempfile
import time
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("reel", PROJECT_ROOT / "reel.py")
assert SPEC is not None and SPEC.loader is not None
reel = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reel)


class ReelUnitTests(unittest.TestCase):
    def test_frame_size_and_fraction_parsing(self) -> None:
        self.assertEqual(reel.frame_size_bytes(4, 2), 24)
        self.assertEqual(reel.parse_fraction("30000/1001"), Fraction(30000, 1001))
        self.assertIsNone(reel.parse_fraction("0/0"))
        self.assertIsNone(reel.parse_fraction("-1"))

    def test_public_functions_reject_nonpositive_fps(self) -> None:
        with self.assertRaisesRegex(ValueError, "Playback FPS"):
            reel.encode_reel(Path("source.mov"), Path("output.reel"), Fraction(0))

        with self.assertRaisesRegex(ValueError, "FPS"):
            reel.show_info(Path("source.reel"), 4, 2, Fraction(-1))

    def test_cut_and_splice_are_byte_exact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.reel"
            first = root / "first.reel"
            second = root / "second.reel"
            joined = root / "joined.reel"
            payload = bytes(range(72))
            source.write_bytes(payload)

            reel.cut_reel(source, first, 0, 24)
            reel.cut_reel(source, second, 24, 72)
            reel.splice_reels([first, second], joined)

            self.assertEqual(joined.read_bytes(), payload)

    def test_existing_output_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "existing.reel"
            output.write_bytes(b"keep")

            with self.assertRaises(FileExistsError):
                reel.ensure_new_output(output)

            self.assertEqual(output.read_bytes(), b"keep")

    def test_verify_accepts_matching_checksum_and_rejects_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.reel"
            source.write_bytes(bytes(range(24)))
            checksum = hashlib.sha256(source.read_bytes()).hexdigest()

            reel.verify_reel(source, 4, 2, checksum)

            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                reel.verify_reel(source, 4, 2, "0" * 64)

    def test_cli_reports_expected_errors_without_traceback(self) -> None:
        error_output = io.StringIO()

        with contextlib.redirect_stderr(error_output):
            status = reel.cli(
                ["verify", "missing.reel", "--width", "4", "--height", "2"]
            )

        self.assertEqual(status, 1)
        self.assertIn("Error:", error_output.getvalue())
        self.assertNotIn("Traceback", error_output.getvalue())

    def test_closed_playback_window_stops_waiting(self) -> None:
        with mock.patch.object(reel.cv2, "waitKey", return_value=-1), mock.patch.object(
            reel.cv2, "getWindowProperty", return_value=0
        ):
            self.assertFalse(reel.wait_until(time.perf_counter() + 1, "REEL"))

    def test_keyboard_interrupt_kills_ffmpeg_and_removes_partial_files(self) -> None:
        class InterruptingStream:
            def read(self, size: int) -> bytes:
                raise KeyboardInterrupt

            def close(self) -> None:
                pass

        class FakeProcess:
            def __init__(self) -> None:
                self.stdout = InterruptingStream()
                self.killed = False
                self.waited = False

            def poll(self) -> None:
                return None

            def kill(self) -> None:
                self.killed = True

            def wait(self) -> int:
                self.waited = True
                return -9

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mov"
            output = root / "output.reel"
            source.write_bytes(b"input")
            process = FakeProcess()

            with mock.patch.object(reel, "require_program"), mock.patch.object(
                reel,
                "probe_video",
                return_value=(4, 2, Fraction(25, 1), Fraction(25, 1)),
            ), mock.patch.object(reel.subprocess, "Popen", return_value=process):
                with self.assertRaises(KeyboardInterrupt):
                    reel.encode_reel(source, output)

            self.assertTrue(process.killed)
            self.assertTrue(process.waited)
            self.assertFalse(output.exists())
            self.assertFalse(output.with_suffix(".txt").exists())


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "FFmpeg and ffprobe are required for the integration test.",
)
class ReelFFmpegIntegrationTests(unittest.TestCase):
    def test_encode_matches_ffmpeg_rgb24_and_records_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mkv"
            output = root / "output.reel"
            expected = root / "expected.rgb"

            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=size=4x2:rate=3:duration=1",
                    "-c:v",
                    "ffv1",
                    str(source),
                ],
                check=True,
            )

            reel.encode_reel(source, output)

            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-noautorotate",
                    "-i",
                    str(source),
                    "-map",
                    "0:v:0",
                    "-an",
                    "-sn",
                    "-dn",
                    "-fps_mode",
                    "passthrough",
                    "-pix_fmt",
                    "rgb24",
                    "-f",
                    "rawvideo",
                    str(expected),
                ],
                check=True,
            )

            self.assertEqual(output.read_bytes(), expected.read_bytes())
            checksum = hashlib.sha256(output.read_bytes()).hexdigest()
            sidecar = output.with_suffix(".txt").read_text(encoding="utf-8")
            self.assertIn(f"SHA-256: {checksum}", sidecar)
            self.assertEqual(output.stat().st_size, 3 * 4 * 2 * 3)


if __name__ == "__main__":
    unittest.main()
