"""Helpers for safe, predictable Windows filenames."""

import re
import unicodedata


def nom_fichier_sur(value, fallback="video", max_length=110):
    """Return a portable filename stem without Windows-reserved characters.

    Project subjects are user/AI text and may contain emoji, separators or
    reserved characters such as ``|``.  They must never be passed directly to
    FFmpeg as an output path.
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text)
    text = re.sub(r"[^A-Za-z0-9._ -]+", " ", text)
    text = re.sub(r"\s+", "_", text).strip("._ ")
    return (text[:max_length].rstrip("._ ") or fallback)
