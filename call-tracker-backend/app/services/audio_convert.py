"""Make call recordings playable in a browser.

Phones (and recorder apps like Cube ACR) often hand us AMR / 3GP audio, which no
browser can play, so the dashboard player silently breaks. Those formats get
transcoded to M4A (AAC) on upload; everything else is stored untouched.

ffmpeg comes from imageio-ffmpeg, which ships its own static binary — nothing has
to be installed on the Render host.
"""

import logging
import os
import subprocess
import tempfile

log = logging.getLogger(__name__)

# Formats browsers can't play, so we convert them. Extensions are lowercase.
CONVERT_EXTENSIONS = {".amr", ".awb", ".3gp", ".3gpp"}
CONVERT_CONTENT_TYPES = {
    "audio/amr",
    "audio/amr-wb",
    "audio/3gpp",
    "audio/3gpp2",
    "video/3gpp",
    "video/3gpp2",
}

# Mono AAC at 64 kbps — plenty for speech, and a fraction of the original size.
TARGET_EXTENSION = ".m4a"
TARGET_CONTENT_TYPE = "audio/mp4"
CONVERT_TIMEOUT_SEC = 60

# What we tell the browser for a stored key, so playback matches what's on disk.
_CONTENT_TYPE_BY_EXTENSION = {
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".flac": "audio/flac",
    ".amr": "audio/amr",
    ".awb": "audio/amr-wb",
    ".3gp": "audio/3gpp",
    ".3gpp": "audio/3gpp",
    ".3g2": "audio/3gpp2",
}

# The file extension for each convertible type, for storing an upload we
# couldn't convert under a name that says what it really is.
_EXTENSION_BY_CONTENT_TYPE = {
    "audio/amr": ".amr",
    "audio/amr-wb": ".awb",
    "audio/3gpp": ".3gp",
    "video/3gpp": ".3gp",
    "audio/3gpp2": ".3g2",
    "video/3gpp2": ".3g2",
}


def extension_of(filename: str | None) -> str:
    return os.path.splitext(filename or "")[1].lower()


def content_type_for(key: str | None, fallback: str | None = None) -> str:
    """Content type implied by a stored key's extension."""
    known = _CONTENT_TYPE_BY_EXTENSION.get(extension_of(key))
    return known or fallback or TARGET_CONTENT_TYPE


def _base_type(content_type: str | None) -> str:
    return (content_type or "").split(";")[0].strip().lower()


def needs_conversion(filename: str | None, content_type: str | None) -> bool:
    if extension_of(filename) in CONVERT_EXTENSIONS:
        return True
    # Some uploads arrive with a useless filename, so trust the declared type too.
    return _base_type(content_type) in CONVERT_CONTENT_TYPES


def original_format(filename: str | None, content_type: str | None) -> tuple[str, str]:
    """(extension, content type) for storing an upload that needed conversion
    but couldn't be converted, so its name and type match its real format.

    The declared content type wins; the filename's extension is used when the
    type says nothing (missing or generic). Only meaningful when
    needs_conversion() is true for the same arguments.
    """
    base_type = _base_type(content_type)
    if base_type in _EXTENSION_BY_CONTENT_TYPE:
        return _EXTENSION_BY_CONTENT_TYPE[base_type], base_type
    ext = extension_of(filename)
    return ext, _CONTENT_TYPE_BY_EXTENSION.get(ext) or content_type or TARGET_CONTENT_TYPE


def playback_content_type(key: str | None, stored: str | None) -> str:
    """What to tell the player: the recording's stored type, unless it is
    missing or not an audio/video type (older rows kept whatever the client
    sent, e.g. application/octet-stream) — then the stored key's extension."""
    if _base_type(stored).startswith(("audio/", "video/")):
        return stored
    return content_type_for(key, stored)


def to_m4a(data: bytes, source_extension: str) -> bytes:
    """Transcode audio bytes to M4A (AAC). Raises on any ffmpeg failure."""
    import imageio_ffmpeg  # imported lazily so a missing binary can't break boot

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    # ffmpeg needs real files: AMR/3GP aren't reliably readable from a pipe, and
    # the MP4 muxer can't write to one at all.
    work_dir = tempfile.mkdtemp(prefix="rec-convert-")
    source = os.path.join(work_dir, f"in{source_extension or '.amr'}")
    target = os.path.join(work_dir, "out.m4a")
    try:
        with open(source, "wb") as fh:
            fh.write(data)
        subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                "-y", "-i", source,
                "-vn", "-c:a", "aac", "-b:a", "64k", "-ac", "1",
                "-movflags", "+faststart",
                target,
            ],
            check=True,
            capture_output=True,
            timeout=CONVERT_TIMEOUT_SEC,
        )
        with open(target, "rb") as fh:
            converted = fh.read()
        if not converted:
            raise RuntimeError("ffmpeg produced an empty file")
        return converted
    finally:
        for path in (source, target):
            try:
                os.remove(path)
            except OSError:
                pass
        try:
            os.rmdir(work_dir)
        except OSError:
            pass
