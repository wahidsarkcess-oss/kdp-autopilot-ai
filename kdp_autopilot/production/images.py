"""Checks for uploaded cover images.

An uploaded image is accepted only if it is a real PNG or JPEG (decoded, not
just named so), within the size and pixel limits, and readable to the end.
It is then re-encoded as a clean PNG, which drops metadata such as camera
location and any data hidden after the image. The original bytes are never
stored.
"""

from __future__ import annotations

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

from kdp_autopilot.files import UploadError, sanitize_filename

MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 80_000_000  # about 8,900 x 8,900; refuses "decompression bomb" files
MIN_IMAGE_SIDE = 200
ALLOWED_EXTENSIONS = ("png", "jpg", "jpeg")
ALLOWED_FORMATS = {"PNG", "JPEG"}


@dataclass(frozen=True)
class CheckedImage:
    filename: str  # sanitised original name
    png: bytes  # re-encoded, metadata-free PNG
    width: int
    height: int
    source_format: str
    sha256: str  # of the re-encoded PNG


def check_image_upload(name: str, data: bytes, *, max_bytes: int = MAX_IMAGE_BYTES) -> CheckedImage:
    safe = sanitize_filename(name, default="image.png")
    ext = safe.rpartition(".")[2].lower() if "." in safe else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadError("Only .png, .jpg and .jpeg images are accepted")
    if not data:
        raise UploadError("The file is empty")
    if len(data) > max_bytes:
        raise UploadError(f"The image is larger than {max_bytes // (1024 * 1024)} MB")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as probe:
                fmt = probe.format
                width, height = probe.size
                if fmt not in ALLOWED_FORMATS:
                    raise UploadError("The file is not a PNG or JPEG image")
                if width * height > MAX_IMAGE_PIXELS:
                    raise UploadError("The image has too many pixels")
                probe.verify()
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                image = ImageOps.exif_transpose(image)
                if image.mode in ("RGBA", "LA", "P", "PA"):
                    rgba = image.convert("RGBA")
                    flat = Image.new("RGB", rgba.size, "white")
                    flat.paste(rgba, mask=rgba.split()[3])
                    image = flat
                elif image.mode != "RGB":
                    image = image.convert("RGB")
                width, height = image.size
                out = io.BytesIO()
                image.save(out, format="PNG", optimize=False)
    except UploadError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise UploadError("The image has too many pixels") from None
    except Exception:
        raise UploadError("The image could not be read. It may be damaged or not a real PNG or JPEG") from None
    if min(width, height) < MIN_IMAGE_SIDE:
        raise UploadError(f"The image is too small (at least {MIN_IMAGE_SIDE} pixels on each side)")
    png = out.getvalue()
    return CheckedImage(safe, png, width, height, fmt, hashlib.sha256(png).hexdigest())


def effective_dpi(pixels_w: int, pixels_h: int, width_in: float, height_in: float) -> float:
    """Resolution an image gets when stretched over a box (the lower of the two directions)."""
    if width_in <= 0 or height_in <= 0:
        return 0.0
    return min(pixels_w / width_in, pixels_h / height_in)
