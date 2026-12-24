"""Colour management for the local queue, including untagged older previews."""
from io import BytesIO
import struct
import zlib

import cv2
import numpy as np
from PIL import Image, ImageCms

from render import encode
from subject_edges import ramp

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
SRGB_BYTES = SRGB.tobytes()


def _profile_chunk():
    # The queue's OpenCV encoder emits an untagged RGB PNG. Add only the
    # standard working profile, without copying EXIF, GPS or other metadata.
    content = b"sRGB\0\0" + zlib.compress(SRGB_BYTES)
    part = b"iCCP" + content
    return struct.pack(">I", len(content)) + part + struct.pack(">I", zlib.crc32(part))


PROFILE_CHUNK = _profile_chunk()


def _source_transform(source):
    """Read the embedded colour space, not the raw channel values as sRGB."""
    try:
        with Image.open(source, formats=["JPEG","PNG","WEBP"]) as im:
            profile = im.info.get("icc_profile")
        if not profile or profile == SRGB_BYTES:
            return None
        origin = ImageCms.ImageCmsProfile(BytesIO(profile))
        if origin.profile.xcolor_space.strip() != "RGB":
            return None
        return ImageCms.buildTransform(
            origin, SRGB, "RGB", "RGB",
            renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC)
    except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
        # Untagged / invalid profiles keep the previous RGB interpretation.
        return None


def source_rgb(rgb, original):
    transform = _source_transform(BytesIO(original))
    if transform is None:
        return rgb
    converted = ImageCms.applyTransform(Image.fromarray(rgb), transform)
    return np.array(converted, copy=True)


def protect_skin(engine, rgb, alpha):
    """Keep opaque skin opaque. Never tint, brighten or blur the RGB image."""
    parts = engine.beauty._skin_parts(rgb)
    skin = parts["face_skin"] + parts["body_skin"]
    h, w = skin.shape
    # Use the *minimum* subject confidence around a pixel, so real transitions
    # at the ears, jawline, neck and individual hairs retain their soft matte.
    coarse = cv2.resize(alpha, (w,h), interpolation=cv2.INTER_AREA)
    inside = cv2.erode(coarse, np.ones((7,7), np.uint8))
    support = ramp(skin, .25, .65) * ramp(inside, .40, .76)
    weight = cv2.resize(support, alpha.shape[::-1], interpolation=cv2.INTER_LINEAR)
    weight *= ramp(alpha, .45, .76)
    # Full coverage causes composite() to copy the original pixel exactly.
    return np.maximum(alpha, weight)


def png_bytes(rgb, standard=True):
    result = encode(rgb)
    if not standard:
        return result
    # Insert iCCP immediately after the fixed-size PNG header and IHDR.
    return result[:33] + PROFILE_CHUNK + result[33:]


def jpeg_bytes(thumb, standard=True):
    output = BytesIO()
    Image.fromarray(thumb).save(output, "JPEG", quality=87,
                                icc_profile=SRGB_BYTES if standard else None)
    return output.getvalue()


def result_bytes(file, source=None):
    """Use one colour path for preview and export. Never rewrite old caches."""
    data = file.read_bytes()
    if source is None:
        return data
    transform = _source_transform(source)
    if transform is None:
        return data
    with Image.open(BytesIO(data), formats=["PNG","JPEG"]) as old:
        if old.info.get("icc_profile") or "srgb" in old.info:
            return data
        rgb = np.asarray(ImageCms.applyTransform(old.convert("RGB"), transform))
    return png_bytes(rgb) if file.suffix == ".png" else jpeg_bytes(rgb)
