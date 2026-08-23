#!/usr/bin/env python3
"""Reference implementation of the REEL 1.0 raw video format."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import string
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO

import cv2
import numpy as np


PIXEL_FORMAT = "RGB24"
FORMAT_VERSION = "1.0"
BYTES_PER_PIXEL = 3
COPY_BUFFER_SIZE = 1024 * 1024


def require_program(name: str) -> None:
    if shutil.which(name) is None:
        raise RuntimeError(
            f"{name} was not found. Install FFmpeg and make sure it is available in PATH."
        )


def validate_dimensions(width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise ValueError("Width and height must be greater than zero.")


def frame_size_bytes(width: int, height: int) -> int:
    validate_dimensions(width, height)
    return width * height * BYTES_PER_PIXEL


def parse_fraction(value: str) -> Fraction | None:
    if not value or value == "0/0":
        return None

    try:
        fps = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return None

    if fps <= 0:
        return None

    return fps


def read_exact(stream: BinaryIO, size: int) -> bytes:
    data = bytearray()

    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            break
        data.extend(chunk)

    return bytes(data)


def copy_exact_bytes(
    source: BinaryIO,
    destination: BinaryIO,
    byte_count: int,
) -> None:
    remaining = byte_count

    while remaining > 0:
        chunk = source.read(min(COPY_BUFFER_SIZE, remaining))

        if not chunk:
            raise RuntimeError("Unexpected end of file while copying bytes.")

        destination.write(chunk)
        remaining -= len(chunk)


def same_path(path_a: Path, path_b: Path) -> bool:
    return path_a.expanduser().resolve() == path_b.expanduser().resolve()


def ensure_input_file(path: Path, label: str) -> None:
    if not path.exists():
        raise FileNotFoundError(f"{label} not found: {path}")

    if not path.is_file():
        raise ValueError(f"{label} is not a regular file: {path}")


def ensure_new_output(path: Path) -> None:
    if path.exists():
        raise FileExistsError(
            f"Output already exists: {path}. "
            "REEL does not overwrite existing files."
        )

    parent = path.parent

    if not parent.exists():
        raise FileNotFoundError(f"Output directory does not exist: {parent}")

    if not parent.is_dir():
        raise ValueError(f"Output parent is not a directory: {parent}")


def ensure_reel_suffix(path: Path) -> Path:
    if path.suffix.lower() == ".reel":
        return path

    return path.with_suffix(".reel")


def format_fraction(value: Fraction | None) -> str:
    if value is None:
        return "unknown"

    return f"{value.numerator}/{value.denominator}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as source:
        while chunk := source.read(COPY_BUFFER_SIZE):
            digest.update(chunk)

    return digest.hexdigest()


def probe_video(
    input_path: Path,
) -> tuple[int, int, Fraction | None, Fraction | None]:
    require_program("ffprobe")

    command = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,avg_frame_rate,r_frame_rate",
        "-of",
        "json",
        str(input_path),
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0:
        raise RuntimeError("ffprobe failed:\n" + result.stderr.strip())

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Could not parse ffprobe output.") from exc

    streams = data.get("streams", [])

    if not streams:
        raise RuntimeError(f"No video stream found in: {input_path}")

    stream = streams[0]

    try:
        width = int(stream.get("width", 0))
        height = int(stream.get("height", 0))
    except (TypeError, ValueError) as exc:
        raise RuntimeError("ffprobe returned invalid video dimensions.") from exc

    validate_dimensions(width, height)

    avg_fps = parse_fraction(stream.get("avg_frame_rate", ""))
    nominal_fps = parse_fraction(stream.get("r_frame_rate", ""))

    return width, height, avg_fps, nominal_fps


def write_text_atomic(path: Path, text: str) -> None:
    ensure_new_output(path)

    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temp_path = Path(temporary.name)
            temporary.write(text)
            temporary.flush()
            os.fsync(temporary.fileno())

        temp_path.replace(path)

    except BaseException:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise


def write_info_file(
    info_path: Path,
    reel_path: Path,
    source_path: Path,
    width: int,
    height: int,
    playback_fps: Fraction | None,
    source_avg_fps: Fraction | None,
    source_nominal_fps: Fraction | None,
    frame_size: int,
    frame_count: int,
    file_size: int,
    sha256: str,
) -> None:
    playback_fps_text = format_fraction(playback_fps)
    source_avg_fps_text = format_fraction(source_avg_fps)
    source_nominal_fps_text = format_fraction(source_nominal_fps)

    if playback_fps is not None:
        playback_fps_decimal = f"{float(playback_fps):.12f}"
        duration_text = (
            f"{float(Fraction(frame_count, 1) / playback_fps):.12f} seconds"
        )
    else:
        playback_fps_decimal = "unknown"
        duration_text = "unknown"

    text = (
        f"REEL {FORMAT_VERSION}\n"
        "\n"
        f"File: {reel_path.name}\n"
        f"Source: {source_path.name}\n"
        f"Width: {width}\n"
        f"Height: {height}\n"
        f"Pixel format: {PIXEL_FORMAT}\n"
        f"Bytes per pixel: {BYTES_PER_PIXEL}\n"
        f"Frame size: {frame_size} bytes\n"
        f"Frame count: {frame_count}\n"
        f"Playback FPS: {playback_fps_text}\n"
        f"Playback FPS decimal: {playback_fps_decimal}\n"
        f"Source avg_frame_rate: {source_avg_fps_text}\n"
        f"Source r_frame_rate: {source_nominal_fps_text}\n"
        f"Duration at playback FPS: {duration_text}\n"
        f"File size: {file_size} bytes\n"
        f"SHA-256: {sha256}\n"
        "\n"
        "Structure:\n"
        "Each frame is stored as one fixed-size block of raw RGB24 pixel data.\n"
        "Frames are stored consecutively with no data between them.\n"
        "The REEL file contains no header, embedded metadata, timestamps, "
        "indices, separators, padding, audio, embedded checksums, or "
        "compression.\n"
        "\n"
        "Formula:\n"
        "FRAME_SIZE = WIDTH × HEIGHT × 3\n"
        "FILE_SIZE = FRAME_COUNT × FRAME_SIZE\n"
    )

    write_text_atomic(info_path, text)


def encode_reel(
    input_path: Path,
    output_path: Path,
    playback_fps: Fraction | None = None,
) -> None:
    if playback_fps is not None and playback_fps <= 0:
        raise ValueError("Playback FPS must be greater than zero.")

    require_program("ffmpeg")
    ensure_input_file(input_path, "Input file")

    if same_path(input_path, output_path):
        raise ValueError("Input and output paths must be different.")

    ensure_new_output(output_path)

    info_path = output_path.with_suffix(".txt")

    if same_path(output_path, info_path):
        raise ValueError("REEL and sidecar output paths must be different.")

    ensure_new_output(info_path)

    width, height, source_avg_fps, source_nominal_fps = probe_video(input_path)

    if playback_fps is None:
        playback_fps = source_avg_fps

    frame_size = frame_size_bytes(width, height)

    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-noautorotate",
        "-i",
        str(input_path),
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
        "pipe:1",
    ]

    temp_path: Path | None = None
    frame_count = 0

    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_output, tempfile.TemporaryFile() as ffmpeg_stderr:
            temp_path = Path(temporary_output.name)

            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=ffmpeg_stderr,
            )

            if process.stdout is None:
                process.kill()
                process.wait()
                raise RuntimeError("Could not open FFmpeg output.")

            try:
                while True:
                    frame_data = read_exact(process.stdout, frame_size)

                    if not frame_data:
                        break

                    if len(frame_data) != frame_size:
                        raise RuntimeError(
                            "FFmpeg produced an incomplete final frame: "
                            f"{len(frame_data)} of {frame_size} bytes."
                        )

                    temporary_output.write(frame_data)
                    frame_count += 1

                return_code = process.wait()

            except BaseException:
                if process.poll() is None:
                    process.kill()
                process.wait()
                raise

            finally:
                process.stdout.close()

            if return_code != 0:
                ffmpeg_stderr.seek(0)
                error_text = ffmpeg_stderr.read().decode(
                    "utf-8",
                    errors="replace",
                ).strip()

                raise RuntimeError(
                    "FFmpeg failed."
                    + ("\n" + error_text if error_text else "")
                )

            if frame_count == 0:
                raise RuntimeError("No frames were decoded.")

            temporary_output.flush()
            os.fsync(temporary_output.fileno())

        expected_size = frame_count * frame_size
        actual_size = temp_path.stat().st_size

        if actual_size != expected_size:
            raise RuntimeError(
                f"REEL size verification failed: {actual_size} != {expected_size}."
            )

        temp_path.replace(output_path)
        temp_path = None
        checksum = sha256_file(output_path)

        write_info_file(
            info_path=info_path,
            reel_path=output_path,
            source_path=input_path,
            width=width,
            height=height,
            playback_fps=playback_fps,
            source_avg_fps=source_avg_fps,
            source_nominal_fps=source_nominal_fps,
            frame_size=frame_size,
            frame_count=frame_count,
            file_size=actual_size,
            sha256=checksum,
        )

    except BaseException:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

        if output_path.exists() and not info_path.exists():
            output_path.unlink(missing_ok=True)

        raise

    print("REEL created")
    print(f"File: {output_path}")
    print(f"Sidecar: {info_path}")
    print(f"Resolution: {width} × {height}")
    print(f"Pixel format: {PIXEL_FORMAT}")
    print(f"Frame size: {frame_size} bytes")
    print(f"Frame count: {frame_count}")
    print(f"Playback FPS: {format_fraction(playback_fps)}")
    print(f"Source avg_frame_rate: {format_fraction(source_avg_fps)}")
    print(f"Source r_frame_rate: {format_fraction(source_nominal_fps)}")
    print(f"File size: {actual_size} bytes")
    print(f"SHA-256: {checksum}")


def verify_reel(
    reel_path: Path,
    width: int,
    height: int,
    expected_sha256: str | None = None,
) -> None:
    ensure_input_file(reel_path, "REEL file")

    frame_size = frame_size_bytes(width, height)
    file_size = reel_path.stat().st_size
    frame_count, remainder = divmod(file_size, frame_size)

    if file_size == 0:
        raise RuntimeError("The REEL file is empty.")

    if remainder != 0:
        raise RuntimeError(
            "The file does not contain an integer number of complete frames."
        )

    checksum = sha256_file(reel_path)

    if expected_sha256 is not None and checksum != expected_sha256:
        raise RuntimeError(
            "SHA-256 mismatch: "
            f"expected {expected_sha256}, calculated {checksum}."
        )

    print("REEL verified")
    print(f"Resolution: {width} × {height}")
    print(f"Pixel format: {PIXEL_FORMAT}")
    print(f"Frame size: {frame_size} bytes")
    print(f"Frame count: {frame_count}")
    print(f"File size: {file_size} bytes")
    print(f"SHA-256: {checksum}")


def show_info(
    reel_path: Path,
    width: int,
    height: int,
    fps: Fraction | None,
) -> None:
    if fps is not None and fps <= 0:
        raise ValueError("FPS must be greater than zero.")

    ensure_input_file(reel_path, "REEL file")

    frame_size = frame_size_bytes(width, height)
    file_size = reel_path.stat().st_size
    frame_count, remainder = divmod(file_size, frame_size)

    print(f"File: {reel_path}")
    print(f"Resolution: {width} × {height}")
    print(f"Pixel format: {PIXEL_FORMAT}")
    print(f"Frame size: {frame_size} bytes")
    print(f"Frame count: {frame_count}")
    print(f"File size: {file_size} bytes")
    print(f"Remainder: {remainder} bytes")

    if fps is not None:
        duration = Fraction(frame_count, 1) / fps
        print(f"FPS: {format_fraction(fps)}")
        print(f"FPS decimal: {float(fps):.12f}")
        print(f"Duration: {float(duration):.12f} seconds")


def window_is_open(window_name: str) -> bool:
    try:
        return cv2.getWindowProperty(window_name, cv2.WND_PROP_VISIBLE) >= 1
    except cv2.error:
        return False


def wait_until(target_time: float, window_name: str) -> bool:
    while True:
        remaining = target_time - time.perf_counter()

        if remaining <= 0:
            break

        wait_ms = max(1, min(10, int(remaining * 1000)))
        key = cv2.waitKey(wait_ms) & 0xFF

        if key in (27, ord("q"), ord("Q")):
            return False

        if not window_is_open(window_name):
            return False

    key = cv2.waitKey(1) & 0xFF

    if key in (27, ord("q"), ord("Q")):
        return False

    return window_is_open(window_name)


def play_reel(
    reel_path: Path,
    width: int,
    height: int,
    fps: Fraction,
    scale: int,
    reverse: bool,
) -> None:
    ensure_input_file(reel_path, "REEL file")

    if fps <= 0:
        raise ValueError("FPS must be greater than zero.")

    if scale <= 0:
        raise ValueError("Scale must be greater than zero.")

    frame_size = frame_size_bytes(width, height)
    file_size = reel_path.stat().st_size
    frame_count, remainder = divmod(file_size, frame_size)

    if remainder != 0:
        raise RuntimeError(
            "The REEL file does not contain an integer number of frames "
            "for the supplied dimensions."
        )

    if frame_count == 0:
        raise RuntimeError("The REEL file contains no frames.")

    display_width = width * scale
    display_height = height * scale
    window_name = "REEL"
    frame_period = 1.0 / float(fps)

    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(window_name, display_width, display_height)

    displayed_frames = 0
    start_time = time.perf_counter()

    try:
        with reel_path.open("rb") as reel:
            while True:
                frame_indices = (
                    range(frame_count - 1, -1, -1)
                    if reverse
                    else range(frame_count)
                )

                for frame_index in frame_indices:
                    reel.seek(frame_index * frame_size)

                    frame_data = read_exact(
                        reel,
                        frame_size,
                    )

                    if len(frame_data) != frame_size:
                        raise RuntimeError("Encountered an incomplete frame.")

                    rgb = np.frombuffer(
                        frame_data,
                        dtype=np.uint8,
                    ).reshape(
                        height,
                        width,
                        3,
                    )

                    bgr = cv2.cvtColor(
                        rgb,
                        cv2.COLOR_RGB2BGR,
                    )

                    if scale != 1:
                        display = cv2.resize(
                            bgr,
                            (
                                display_width,
                                display_height,
                            ),
                            interpolation=cv2.INTER_NEAREST,
                        )
                    else:
                        display = bgr

                    cv2.imshow(
                        window_name,
                        display,
                    )

                    displayed_frames += 1
                    target_time = (
                        start_time
                        + displayed_frames
                        * frame_period
                    )

                    if not wait_until(target_time, window_name):
                        return

    finally:
        try:
            cv2.destroyWindow(window_name)
        except cv2.error:
            pass


def write_binary_range_atomic(
    input_path: Path,
    output_path: Path,
    start_byte: int,
    byte_count: int,
) -> None:
    ensure_new_output(output_path)

    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temp_path = Path(temporary.name)

            with input_path.open("rb") as source:
                source.seek(start_byte)
                copy_exact_bytes(source, temporary, byte_count)

            temporary.flush()
            os.fsync(temporary.fileno())

        if temp_path.stat().st_size != byte_count:
            raise RuntimeError("Byte-copy verification failed.")

        temp_path.replace(output_path)
        temp_path = None

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def cut_reel(
    input_path: Path,
    output_path: Path,
    start_byte: int,
    end_byte: int,
) -> None:
    ensure_input_file(input_path, "REEL file")

    if same_path(input_path, output_path):
        raise ValueError("Input and output paths must be different.")

    file_size = input_path.stat().st_size

    if start_byte < 0:
        raise ValueError("Start byte cannot be negative.")

    if end_byte <= start_byte:
        raise ValueError("End byte must be greater than start byte.")

    if end_byte > file_size:
        raise ValueError(
            f"End byte {end_byte} exceeds file size {file_size}."
        )

    output_size = end_byte - start_byte

    write_binary_range_atomic(
        input_path=input_path,
        output_path=output_path,
        start_byte=start_byte,
        byte_count=output_size,
    )

    print("REEL segment created")
    print(f"File: {output_path}")
    print(f"Start byte: {start_byte}")
    print(f"End byte: {end_byte}")
    print(f"Size: {output_size} bytes")


def splice_reels(
    input_paths: list[Path],
    output_path: Path,
) -> None:
    if len(input_paths) < 2:
        raise ValueError("At least two REEL files are required.")

    for path in input_paths:
        ensure_input_file(path, "REEL file")

        if same_path(path, output_path):
            raise ValueError(
                f"Output path must be different from every input path: {path}"
            )

    ensure_new_output(output_path)

    total_size = sum(path.stat().st_size for path in input_paths)
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temp_path = Path(temporary.name)

            for path in input_paths:
                with path.open("rb") as source:
                    copy_exact_bytes(
                        source,
                        temporary,
                        path.stat().st_size,
                    )

            temporary.flush()
            os.fsync(temporary.fileno())

        if temp_path.stat().st_size != total_size:
            raise RuntimeError("Splice size verification failed.")

        temp_path.replace(output_path)
        temp_path = None

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    print("REEL splice created")
    print(f"File: {output_path}")
    print(f"Size: {total_size} bytes")


def parse_fps_argument(value: str) -> Fraction:
    fps = parse_fraction(value)

    if fps is None:
        raise argparse.ArgumentTypeError(
            "FPS must be a positive number or fraction, for example 30 or 30000/1001."
        )

    return fps


def parse_sha256_argument(value: str) -> str:
    checksum = value.strip().lower()

    if len(checksum) != 64 or any(
        character not in string.hexdigits for character in checksum
    ):
        raise argparse.ArgumentTypeError(
            "SHA-256 must contain exactly 64 hexadecimal characters."
        )

    return checksum


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=(
            f"REEL {FORMAT_VERSION} — raw RGB24 video format with fixed-size frames."
        )
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    encode_parser = commands.add_parser(
        "encode",
        help="Convert a video into a REEL file.",
    )
    encode_parser.add_argument("input", type=Path)
    encode_parser.add_argument("output", type=Path, nargs="?")
    encode_parser.add_argument(
        "--fps",
        type=parse_fps_argument,
        help=(
            "Playback FPS to record in the sidecar text file. "
            "Defaults to ffprobe avg_frame_rate when available."
        ),
    )

    play_parser = commands.add_parser(
        "play",
        help="Play a REEL file continuously.",
    )
    play_parser.add_argument("input", type=Path)
    play_parser.add_argument("--width", type=int, required=True)
    play_parser.add_argument("--height", type=int, required=True)
    play_parser.add_argument("--fps", type=parse_fps_argument, required=True)
    play_parser.add_argument("--scale", type=int, default=1)
    play_parser.add_argument(
        "--reverse",
        action="store_true",
        help="Read the REEL from the final frame to the first frame.",
    )

    verify_parser = commands.add_parser(
        "verify",
        help="Verify the REEL frame structure.",
    )
    verify_parser.add_argument("input", type=Path)
    verify_parser.add_argument("--width", type=int, required=True)
    verify_parser.add_argument("--height", type=int, required=True)
    verify_parser.add_argument(
        "--sha256",
        type=parse_sha256_argument,
        help="Expected SHA-256 checksum from the sidecar file.",
    )

    info_parser = commands.add_parser(
        "info",
        help="Show information about a REEL file.",
    )
    info_parser.add_argument("input", type=Path)
    info_parser.add_argument("--width", type=int, required=True)
    info_parser.add_argument("--height", type=int, required=True)
    info_parser.add_argument("--fps", type=parse_fps_argument)

    cut_parser = commands.add_parser(
        "cut",
        help="Copy a REEL byte range without decoding it.",
    )
    cut_parser.add_argument("input", type=Path)
    cut_parser.add_argument("output", type=Path)
    cut_parser.add_argument("--start-byte", type=int, required=True)
    cut_parser.add_argument("--end-byte", type=int, required=True)

    splice_parser = commands.add_parser(
        "splice",
        help="Concatenate REEL files directly at the byte level.",
    )
    splice_parser.add_argument("output", type=Path)
    splice_parser.add_argument("inputs", type=Path, nargs="+")

    args = parser.parse_args(argv)

    if args.command == "encode":
        output_path = (
            ensure_reel_suffix(args.output)
            if args.output is not None
            else args.input.with_suffix(".reel")
        )
        encode_reel(
            args.input,
            output_path,
            playback_fps=args.fps,
        )

    elif args.command == "play":
        play_reel(
            args.input,
            args.width,
            args.height,
            args.fps,
            args.scale,
            args.reverse,
        )

    elif args.command == "verify":
        verify_reel(
            args.input,
            args.width,
            args.height,
            args.sha256,
        )

    elif args.command == "info":
        show_info(
            args.input,
            args.width,
            args.height,
            args.fps,
        )

    elif args.command == "cut":
        cut_reel(
            args.input,
            ensure_reel_suffix(args.output),
            args.start_byte,
            args.end_byte,
        )

    elif args.command == "splice":
        splice_reels(
            args.inputs,
            ensure_reel_suffix(args.output),
        )


def cli(argv: list[str] | None = None) -> int:
    try:
        main(argv)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, ValueError, cv2.error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
