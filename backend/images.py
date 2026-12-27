"""Image handling: validate, blur faces, strip GPS/EXIF metadata (privacy), shrink, fingerprint."""
import io
from typing import NamedTuple

from PIL import Image, ImageOps

from . import privacy

Image.MAX_IMAGE_PIXELS = 40_000_000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}


class Processed(NamedTuple):
    jpeg: bytes      # cleaned photo, ready to store
    phash: str       # 64-bit perceptual fingerprint (hex)
    blurred: int     # how many faces / plates were blurred


def dhash(img, size=8):
    """64-bit 'difference hash': a tiny fingerprint that stays similar for similar photos."""
    small = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = small.tobytes()  # one byte per pixel in 'L' mode
    bits = 0
    for row in range(size):
        for col in range(size):
            left = px[row * (size + 1) + col]
            right = px[row * (size + 1) + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def hamming(hex_a, hex_b):
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()


def process_upload(data):
    """Validate and clean an uploaded photo. Raises ValueError for bad files."""
    try:
        img = Image.open(io.BytesIO(data))
        fmt = img.format
        img.load()
    except Exception as exc:
        raise ValueError("That file is not a valid image.") from exc
    if fmt not in ALLOWED_FORMATS:
        raise ValueError("Please upload a JPEG, PNG or WEBP photo.")
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((1600, 1600))
    img, blurred = privacy.blur_sensitive(img)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)  # saving fresh drops EXIF, including GPS
    return Processed(out.getvalue(), dhash(img), blurred)
