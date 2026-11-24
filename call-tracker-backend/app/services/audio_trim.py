"""Trimming WhatsApp recordings to the call (privacy: never store room audio).

Cube ACR sometimes keeps recording after a WhatsApp call ends, so its file can
hold minutes to hours of room audio. A WhatsApp recording is kept from 0 s to
the call's duration_sec + KEEP_AFTER_CALL_SEC (the Cube file starts at most
15 s before the call), re-encoded as M4A (AAC 64k mono, like every converted
upload). Used at upload (recording_service), when a Cube file is merged into
a call (whatsapp_merge) and by scripts/privacy_cleanup_whatsapp.py --trim.

Everything works on local files: the caller never writes the untrimmed audio
to storage. ffmpeg comes from imageio-ffmpeg, like audio_convert.
"""
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from typing import BinaryIO, Iterator, Optional

from app.services import audio_convert

# Kept after the call's duration.
KEEP_AFTER_CALL_SEC = 30
# How far the trimmed file's length may be from what was asked for.
LENGTH_TOLERANCE_SEC = 2
# How much shorter than expected it may be (source lengths can be estimates).
SHORT_TOLERANCE = 0.10
PROBE_TIMEOUT_SEC = 120
TRIM_TIMEOUT_SEC = 900
COPY_CHUNK_BYTES = 1024 * 1024

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)")


class TrimFailed(RuntimeError):
    """The audio could not be trimmed, or the result could not be confirmed.
    Nothing may be stored then."""


def keep_seconds(duration_sec: Optional[int]) -> int:
    """How much of a WhatsApp recording is kept: the call + KEEP_AFTER_CALL_SEC."""
    return (duration_sec or 0) + KEEP_AFTER_CALL_SEC


def _ffmpeg(*args: str, timeout: int) -> subprocess.CompletedProcess:
    import imageio_ffmpeg  # lazily, so a missing binary can't break boot
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", *args],
                          capture_output=True, text=True, timeout=timeout)


def parse_duration(ffmpeg_stderr: str) -> Optional[float]:
    """Seconds from ffmpeg's "Duration: HH:MM:SS.ss" line, or None."""
    m = _DURATION_RE.search(ffmpeg_stderr or "")
    if not m:
        return None
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def probe_seconds(path_or_url: str) -> Optional[float]:
    """The audio length from the file's header (a local path or a URL), or
    None if it can't be read."""
    try:
        r = _ffmpeg("-i", path_or_url, timeout=PROBE_TIMEOUT_SEC)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return parse_duration(r.stderr)


def trim_file(src: str, keep_sec: float, out: str, source_sec: Optional[float] = None) -> float:
    """Write 0 s .. keep_sec of `src` to `out` as M4A (AAC 64k mono) and
    return the new file's length. `source_sec` (src's length, if known) is what
    the result is checked against when it is shorter than keep_sec. Raises
    TrimFailed if ffmpeg fails or the result's length is not what was asked."""
    try:
        res = _ffmpeg("-loglevel", "error", "-y", "-i", src, "-t", str(keep_sec),
                      "-vn", "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-movflags", "+faststart", out,
                      timeout=TRIM_TIMEOUT_SEC)
    except (subprocess.TimeoutExpired, OSError) as e:
        raise TrimFailed(f"ffmpeg did not finish: {e}") from e
    if res.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
        raise TrimFailed(f"ffmpeg failed: {(res.stderr or '').strip()[-500:]}")
    new_sec = probe_seconds(out)
    if new_sec is None:
        raise TrimFailed("the trimmed file's length can't be read")
    # Never longer than asked: the privacy rule, checked strictly.
    if new_sec > keep_sec + LENGTH_TOLERANCE_SEC:
        raise TrimFailed(f"the trimmed file is {new_sec:.1f} s, more than {keep_sec} s")
    # Not cut short either. Loose: a header-less format (AMR) only has an
    # estimated length (ffmpeg guesses it from the bitrate, a few % off).
    expected = min(keep_sec, source_sec) if source_sec is not None else None
    if expected is not None and new_sec < expected * (1 - SHORT_TOLERANCE) - LENGTH_TOLERANCE_SEC:
        raise TrimFailed(f"the trimmed file is {new_sec:.1f} s, expected about {expected:.1f} s")
    return new_sec


@dataclass
class PreparedAudio:
    """A WhatsApp recording ready to store: `path` is the local file to store."""
    path: str
    extension: str               # of the file to store (".m4a" when re-encoded)
    content_type: Optional[str]  # None: the upload's own type (stored as it came)
    source_sec: Optional[float]  # the upload's length; None if unreadable
    stored_sec: float            # the stored file's length

    @property
    def trimmed_sec(self) -> Optional[float]:
        """Seconds cut off; None when the upload's length is unknown."""
        if self.source_sec is None:
            return None
        return max(0.0, self.source_sec - self.stored_sec)


@contextmanager
def prepared_whatsapp_audio(source: BinaryIO, source_extension: str, keep_sec: float,
                            needs_conversion: bool) -> Iterator[PreparedAudio]:
    """Copy the upload to a private temp directory and make it the file to
    store: 0 s .. keep_sec of it. A file already within keep_sec that needs
    no conversion is stored as it came; anything else (longer, AMR/3GP, or of
    unreadable length) is re-encoded to M4A with ffmpeg's -t keep_sec. The
    directory is removed on exit. Raises TrimFailed before yielding."""
    work = tempfile.mkdtemp(prefix="rec-trim-")
    try:
        src = os.path.join(work, "in" + (source_extension or ".m4a"))
        with open(src, "wb") as fh:
            shutil.copyfileobj(source, fh, COPY_CHUNK_BYTES)
        source_sec = probe_seconds(src)
        if not needs_conversion and source_sec is not None and source_sec <= keep_sec:
            yield PreparedAudio(src, source_extension, None, source_sec, source_sec)
            return
        out = os.path.join(work, "out" + audio_convert.TARGET_EXTENSION)
        stored_sec = trim_file(src, keep_sec, out, source_sec)
        yield PreparedAudio(out, audio_convert.TARGET_EXTENSION, audio_convert.TARGET_CONTENT_TYPE,
                            source_sec, stored_sec)
    finally:
        shutil.rmtree(work, ignore_errors=True)
