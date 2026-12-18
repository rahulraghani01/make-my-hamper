"""Image optimisation: every uploaded photo is resized and saved as WebP, so pages stay light.

New uploads are handled automatically (pre_save signal, connected in apps.py).
Existing files: python manage.py optimize_images
"""
import io
import logging
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from django.db.models import ImageField
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

QUALITY = 82
MIN_BYTES = 120 * 1024  # smaller files are left alone unless they are oversized

# longest side in pixels, per upload folder (a little over 2x the largest size each is shown at)
MAX_SIDE = {"profile": 400, "taxonomy": 1400, "products": 1600, "builder": 1000}
DEFAULT_MAX_SIDE = 1600


def max_side_for(name):
    top = PurePosixPath(name).parts[0] if name else ""
    return MAX_SIDE.get(top.lower(), DEFAULT_MAX_SIDE)


def is_real_image(fileobj, formats=("JPEG", "PNG", "WEBP"), max_pixels=40_000_000):
    """True only when Pillow can read the file as one of `formats` (the browser's content type
    and the file name can both be faked)."""
    try:
        fileobj.seek(0)
        with Image.open(fileobj) as img:
            ok = img.format in formats and img.width * img.height <= max_pixels
            img.verify()
        return ok
    except Exception:
        return False
    finally:
        try:
            fileobj.seek(0)
        except Exception:
            pass


def optimise(fileobj, name):
    """Returns (new_name, bytes) for a smaller WebP copy, or None when the original is already fine."""
    try:
        fileobj.seek(0)
        raw = fileobj.read()
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:  # not an image Pillow can read - keep it as it is
        return None
    limit = max_side_for(name)
    too_big = max(img.size) > limit
    if (len(raw) < MIN_BYTES or img.format == "WEBP") and not too_big:
        return None  # already small, or already WebP at a sensible size
    if getattr(img, "is_animated", False):
        return None
    img = ImageOps.exif_transpose(img)
    if too_big:
        img.thumbnail((limit, limit), Image.LANCZOS)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if "A" in img.getbands() or img.mode == "P" else "RGB")
    out = io.BytesIO()
    img.save(out, "WEBP", quality=QUALITY, method=6)
    data = out.getvalue()
    if len(data) >= len(raw) and not too_big:
        return None
    return str(PurePosixPath(name).with_suffix(".webp")), data


def optimise_new_uploads(sender, instance, **kwargs):
    """pre_save: shrink freshly uploaded images before they are written to disk."""
    for field in instance._meta.fields:
        if not isinstance(field, ImageField):
            continue
        file = getattr(instance, field.attname)
        if not file or getattr(file, "_committed", True):
            continue  # nothing new uploaded in this field
        upload_to = field.upload_to if isinstance(field.upload_to, str) else ""
        result = optimise(file.file, f"{upload_to}/{PurePosixPath(file.name).name}")
        if result is None:
            continue
        new_name, data = result
        file.file = ContentFile(data)
        file.name = PurePosixPath(new_name).name
        logger.info("Optimised upload %s -> %s (%d KB)", file.name, new_name, len(data) // 1024)
