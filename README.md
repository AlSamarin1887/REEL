# REEL 1.0

REEL is a raw moving-image format and reference implementation.

A `.reel` file contains only uncompressed RGB24 frames stored consecutively.

```text
[FRAME 0][FRAME 1][FRAME 2] ... [FRAME N]
```

There is no header, embedded metadata, timestamp, index, separator, padding, compression, audio, or embedded checksum.

## Format

Each pixel is stored as three 8-bit values:

```text
R G B
```

Pixels are stored left to right and rows top to bottom.

```text
FRAME_SIZE = WIDTH × HEIGHT × 3
FILE_SIZE  = FRAME_COUNT × FRAME_SIZE
```

Width, height, and frame rate are not stored in the `.reel` file. The encoder writes them, together with a SHA-256 checksum, to a separate `.txt` sidecar file. Preserve both files together.

## Requirements

- Python 3.10+
- FFmpeg / ffprobe
- NumPy
- OpenCV

```bash
python -m pip install -r requirements.txt
```

The examples below use `python`. Use `python3` instead if required by your system.

## Encode

```bash
python reel.py encode input.mp4
```

Creates:

```text
input.reel
input.txt
```

REEL never overwrites existing output files.

The first video stream is decoded to RGB24. Audio and other streams are ignored. Source timestamps, variable frame timing, rotation metadata, and other container metadata are not stored. Frames remain in decoder output order, and automatic rotation is disabled.

An explicit playback frame rate may be recorded in the sidecar file:

```bash
python reel.py encode input.mp4 --fps 30
```

`--fps` records a playback value only. It does not resample, duplicate, or remove frames.

## Play

```bash
python reel.py play input.reel --width 320 --height 200 --fps 30
```

Playback loops continuously. Press `Q` or `Esc`, or close the window, to stop.

Optional display scaling:

```bash
python reel.py play input.reel --width 320 --height 200 --fps 30 --scale 3
```

Reverse playback reads the same REEL file from the final frame to the first frame without creating a reversed copy:

```bash
python reel.py play input.reel --width 320 --height 200 --fps 30 --reverse
```

## Verify

```bash
python reel.py verify input.reel --width 320 --height 200
```

Checks:

```text
FILE_SIZE % (WIDTH × HEIGHT × 3) == 0
```

This verifies only that the file contains an integer number of frames for the supplied dimensions.

The command also prints the calculated SHA-256 checksum. To compare it directly with the value recorded in the sidecar:

```bash
python reel.py verify input.reel --width 320 --height 200 --sha256 CHECKSUM_FROM_SIDECAR
```

## Info

```bash
python reel.py info input.reel --width 320 --height 200 --fps 30
```

## Cut

Copy a byte range without decoding the frame data:

```bash
python reel.py cut input.reel part.reel --start-byte 0 --end-byte 1920000
```

The range is:

```text
[start-byte, end-byte)
```

`cut` does not enforce frame boundaries.

For a cut between frames:

```text
CUT_POSITION = FRAME_NUMBER × FRAME_SIZE
```

## Splice

Concatenate files directly at the byte level:

```bash
python reel.py splice edited.reel part_b.reel part_a.reel
```

No decoding, rendering, or transcoding takes place.

`splice` does not validate dimensions, frame boundaries, or compatibility between inputs, and it does not create a sidecar file. The operator is responsible for preserving the intended frame interpretation and creating archival documentation for the result.

## Integrity and preservation

The encoder records the `.reel` file's SHA-256 checksum in its sidecar. Recalculate and compare this value after copying or migrating the files. Because the format deliberately contains no embedded metadata, the sidecar is essential for interpretation and should be preserved with the `.reel` file.

For institutional storage, keep additional collection-level records outside REEL, including provenance, rights, source-media checksums, software version, operating environment, and any intended display configuration.

## Tests

Run the automated test suite from the project directory:

```bash
python -m unittest discover -s tests -v
```

The FFmpeg integration test runs when both `ffmpeg` and `ffprobe` are available.

## Defining properties

1. Packed RGB24.
2. Fixed width and height.
3. Exactly `WIDTH × HEIGHT × 3` bytes per frame.
4. Frames stored consecutively.
5. No data before, between, or after frames.
6. No metadata embedded in the `.reel` file.

The supplied `reel.py` is the REEL 1.0 reference implementation.

## License

Released under the [MIT License](LICENSE).
