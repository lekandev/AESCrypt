"""Reading PNG, JPEG and DICOM files, and drawing the sample scans."""
import io
import warnings

import numpy as np
from PIL import Image, ImageFilter

MAX_PIXELS = 4096 * 4096
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class BadImage(ValueError):
    """The upload is not an image this app accepts. The message is shown to the user."""


def is_dicom(data: bytes) -> bool:
    return data[128:132] == b"DICM"


def load(data: bytes):
    """Return (kind, picture). `picture` is None for DICOM files we cannot draw."""
    if is_dicom(data):
        return "DICOM", _dicom_picture(data)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            if img.format not in ("PNG", "JPEG"):
                raise BadImage("Choose a PNG, JPEG or DICOM file.")
            if min(img.size) < 8:
                raise BadImage("The image must be at least 8 × 8 pixels.")
            img.load()
    except BadImage:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise BadImage("The image is too large. The limit is 4096 × 4096 pixels.") from None
    except Exception:
        raise BadImage("Choose a PNG, JPEG or DICOM file.") from None
    kind = img.format
    if img.mode.startswith("I") or img.mode == "F":      # 16-bit greyscale
        img = _to_8bit(np.asarray(img))
    else:
        img = img.convert("L" if img.mode in ("1", "L", "LA") else "RGB")
    return kind, img


def _to_8bit(array) -> Image.Image:
    a = array.astype(np.float32)
    low, high = float(a.min()), float(a.max())
    scaled = (a - low) * (255.0 / (high - low)) if high > low else np.zeros_like(a)
    return Image.fromarray(scaled.astype(np.uint8))


def _dicom_picture(data: bytes):
    try:
        import pydicom
        ds = pydicom.dcmread(io.BytesIO(data))
        frames = int(ds.get("NumberOfFrames", 1) or 1)
        if int(ds.Rows) * int(ds.Columns) * frames > MAX_PIXELS:
            return None
        pixels = ds.pixel_array
        if frames > 1:
            pixels = pixels[frames // 2]                 # show the middle slice
        if pixels.ndim == 3:
            return Image.fromarray(pixels.astype(np.uint8)).convert("RGB")
        img = _to_8bit(pixels)
        if ds.get("PhotometricInterpretation") == "MONOCHROME1":
            img = Image.eval(img, lambda v: 255 - v)
        return img
    except Exception:
        # Compressed or unusual DICOM: still encrypted, just not previewed.
        return None


def png_bytes(img: Image.Image, max_side: int = 768, sharp: bool = False) -> bytes:
    if max(img.size) > max_side:
        img = img.copy()
        img.thumbnail((max_side, max_side), Image.NEAREST if sharp else Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


SAMPLES = {"head": "Head CT sample", "chest": "Chest X-ray sample"}


def sample(name: str, side: int = 512) -> bytes:
    """A drawn, synthetic scan. It contains no patient data."""
    y, x = np.mgrid[-1:1:side * 1j, -1:1:side * 1j].astype(np.float32)

    def oval(cx, cy, a, b):
        return ((x - cx) / a) ** 2 + ((y - cy) / b) ** 2 <= 1

    img = np.zeros((side, side), np.float32)
    if name == "head":
        for shape, value in [(oval(0, 0, .72, .9), 225), (oval(0, .01, .65, .83), 92),
                             (oval(0, .02, .6, .77), 108), (oval(-.17, -.12, .1, .28), 40),
                             (oval(.17, -.12, .1, .28), 40), (oval(.2, .42, .1, .09), 178),
                             (oval(-.25, .35, .07, .11), 70)]:
            img[shape] = value
        img[(np.abs(x) < .008) & (y > -.76) & (y < -.45)] = 190
    else:
        img[oval(0, .15, .93, 1.05)] = 115
        img[oval(-.39, 0, .29, .62)] = 45
        img[oval(.39, 0, .29, .62)] = 45
        for i in range(7):                                       # ribs
            curve = -.55 + i * .17 + .28 * (np.abs(x) - .35) ** 2
            img[(np.abs(y - curve) < .022) & (np.abs(x) > .09) & (np.abs(x) < .72)] += 48
        img[(np.abs(x) < .075) & (y > -.8)] = 180                # spine
        img[oval(.13, .27, .24, .27)] = 165                      # heart
    noise = np.random.default_rng(7).normal(0, 5, img.shape)
    img = np.clip(img + np.where(img > 0, noise, 0), 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(img).filter(ImageFilter.GaussianBlur(side / 500)).save(out, "PNG")
    return out.getvalue()
