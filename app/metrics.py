"""The measurements described in Chapter 2 of the project report."""
import os
import platform
import statistics
import time
import tracemalloc

import numpy as np
import psutil
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image

from . import crypto

SIZES = [256, 512, 1024, 2048, 4096]   # side of each synthetic 8-bit image
REPEATS = 30


def entropy(a) -> float:
    p = np.bincount(a.ravel(), minlength=256) / a.size
    p = p[p > 0]
    return abs(float(-(p * np.log2(p)).sum()))


def correlation(a, direction: str) -> float:
    """Correlation between neighbouring pixels. Large images are sampled."""
    first, second = {
        "horizontal": (a[:, :-1], a[:, 1:]),
        "vertical": (a[:-1, :], a[1:, :]),
        "diagonal": (a[:-1, :-1], a[1:, 1:]),
    }[direction]
    first, second = first.ravel(), second.ravel()
    if first.size > 500_000:
        pick = np.random.default_rng(0).integers(0, first.size, 500_000)
        first, second = first[pick], second[pick]
    if first.std() == 0 or second.std() == 0:
        return 0.0
    return float(np.corrcoef(first, second)[0, 1])


def npcr_uaci(c1, c2):
    npcr = float(np.mean(c1 != c2) * 100)
    uaci = float(np.mean(np.abs(c1.astype(np.int16) - c2.astype(np.int16))) / 255 * 100)
    return npcr, uaci


def mse_psnr(a, b):
    """PSNR is None when the images are identical (infinite PSNR)."""
    mse = float(np.mean((a.astype(np.int32) - b.astype(np.int32)) ** 2))
    return mse, (None if mse == 0 else float(10 * np.log10(255 ** 2 / mse)))


def _cipher_pixels(cipher, nonce, pixels):
    out = cipher.encrypt(nonce, pixels.tobytes(), None)[:-crypto.TAG_LEN]
    return np.frombuffer(out, np.uint8).reshape(pixels.shape)


def encrypted_view(picture: Image.Image) -> Image.Image:
    """The greyscale pixels after encryption, drawn as an image."""
    plain = np.asarray(picture.convert("L"))
    cipher = AESGCM(AESGCM.generate_key(bit_length=256))
    return Image.fromarray(_cipher_pixels(cipher, os.urandom(crypto.NONCE_LEN), plain))


def analyse(picture: Image.Image):
    """Encrypt the greyscale pixels with a throwaway key and compare statistics."""
    plain = np.asarray(picture.convert("L"))
    cipher = AESGCM(AESGCM.generate_key(bit_length=256))
    nonce = os.urandom(crypto.NONCE_LEN)
    enc = _cipher_pixels(cipher, nonce, plain)

    changed = plain.copy()
    centre = (changed.shape[0] // 2, changed.shape[1] // 2)
    changed[centre] ^= 1                      # change one pixel by one grey level

    fresh = npcr_uaci(enc, _cipher_pixels(cipher, os.urandom(crypto.NONCE_LEN), changed))
    # Reusing a nonce is unsafe for real data. It is done only here, with a key
    # that is thrown away, to show where the NPCR score really comes from.
    reused = npcr_uaci(enc, _cipher_pixels(cipher, nonce, changed))

    def describe(a):
        return {
            "entropy": entropy(a),
            "horizontal": correlation(a, "horizontal"),
            "vertical": correlation(a, "vertical"),
            "diagonal": correlation(a, "diagonal"),
            "histogram": np.bincount(a.ravel() // 4, minlength=64).tolist(),
        }

    stats = {"original": describe(plain), "encrypted": describe(enc),
             "fresh": fresh, "reused": reused}
    return stats


def measure(key: bytes, label: str, data: bytes, repeats: int = REPEATS) -> dict:
    """Time, CPU and memory for AES-256-GCM on one file."""
    enc_ms, dec_ms = [], []
    for _ in range(repeats):
        t0 = time.perf_counter()
        blob = crypto.encrypt(key, data, "benchmark")
        t1 = time.perf_counter()
        plain = crypto.decrypt(key, blob, "benchmark")
        t2 = time.perf_counter()
        enc_ms.append((t1 - t0) * 1000)
        dec_ms.append((t2 - t1) * 1000)
    exact = plain == data
    del blob, plain

    # CPU use: keep working for a fifth of a second so the clock can resolve it.
    wall, cpu = time.perf_counter(), time.process_time()
    while time.perf_counter() - wall < 0.2:
        crypto.decrypt(key, crypto.encrypt(key, data, "benchmark"), "benchmark")
    cpu_percent = (time.process_time() - cpu) / (time.perf_counter() - wall) * 100

    # Extra memory needed for one encrypt and decrypt (measured separately,
    # because tracing slows the code down).
    tracemalloc.start()
    blob = crypto.encrypt(key, data, "benchmark")
    plain = crypto.decrypt(key, blob, "benchmark")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    return {
        "label": label,
        "bytes": len(data),
        "repeats": repeats,
        "encrypt_ms": statistics.mean(enc_ms),
        "encrypt_sd": statistics.stdev(enc_ms),
        "decrypt_ms": statistics.mean(dec_ms),
        "decrypt_sd": statistics.stdev(dec_ms),
        "encrypt_mbps": len(data) / 1e6 / (statistics.mean(enc_ms) / 1000),
        "decrypt_mbps": len(data) / 1e6 / (statistics.mean(dec_ms) / 1000),
        "cpu_percent": cpu_percent,
        "peak_memory_mb": peak / 1e6,
        "exact_recovery": exact,
    }


def synthetic(side: int) -> bytes:
    """Uncompressed 8-bit pixel data of side × side."""
    return (np.arange(side * side, dtype=np.uint32) % 251).astype(np.uint8).tobytes()


def machine() -> dict:
    return {
        "system": f"{platform.system()} {platform.machine()}",
        "python": platform.python_version(),
        "cpu_cores": os.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 1024 ** 3, 1),
        "process_memory_mb": round(psutil.Process().memory_info().rss / 1e6, 1),
    }
