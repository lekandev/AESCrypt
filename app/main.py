"""MedCrypt: encrypted medical image uploads, with no accounts."""
import csv
import hashlib
import io
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from cryptography.exceptions import InvalidTag
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from . import crypto, images, metrics, storage

MAX_UPLOAD = 10 * 1024 * 1024
BASE = Path(__file__).parent
DATA_DIR = Path(os.environ.get("MEDCRYPT_DATA", BASE.parent / "data"))

KEY = crypto.load_key(DATA_DIR)
store = storage.Store(DATA_DIR)
benchmark_lock = threading.Lock()
templates = Jinja2Templates(directory=str(BASE / "templates"))


def filesize(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 ** 2:.2f} MB"


def when(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%d %b, %H:%M UTC")


templates.env.filters.update(filesize=filesize, when=when)


class Visitor(BaseHTTPMiddleware):
    """Give each browser a random ID so people only see their own uploads."""

    async def dispatch(self, request, call_next):
        token = request.cookies.get("medcrypt_visitor", "")
        is_new = not 20 <= len(token) <= 100
        if is_new:
            token = secrets.token_urlsafe(32)
        request.state.owner = hashlib.sha256(token.encode()).hexdigest()
        response = await call_next(request)
        if is_new:
            response.set_cookie("medcrypt_visitor", token, max_age=storage.KEEP_SECONDS,
                                httponly=True, samesite="lax",
                                secure=request.url.scheme == "https")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-store"   # never cache decrypted data
        return response


app = FastAPI(title="MedCrypt")
app.add_middleware(Visitor)
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


def page(request, name, status_code=200, **context):
    return templates.TemplateResponse(request, name, context, status_code=status_code)


async def on_http_error(request, exc):
    return page(request, "error.html", exc.status_code, message=exc.detail)


app.add_exception_handler(StarletteHTTPException, on_http_error)


# ---------- helpers ----------

def read_meta(row) -> dict:
    return json.loads(crypto.decrypt(KEY, row["meta"], f"meta:{row['id']}"))


def find(request, record_id):
    row = store.get(record_id, request.state.owner)
    if row is None:
        raise HTTPException(404, "That file does not exist, has been deleted, or belongs to another browser.")
    return row


def open_record(row):
    """Decrypt a stored file. Returns (details, original bytes)."""
    try:
        return read_meta(row), crypto.decrypt(KEY, row["data"], f"file:{row['id']}")
    except InvalidTag:
        raise HTTPException(409, "Decryption was refused: the stored data was changed, "
                                 "or the server key is different.") from None


def save_upload(owner: str, name: str, patient_ref: str, data: bytes) -> str:
    """Encrypt, check that decryption recovers the file exactly, then store."""
    kind, picture = images.load(data)
    record_id = secrets.token_urlsafe(9)

    t0 = time.perf_counter()
    blob = crypto.encrypt(KEY, data, f"file:{record_id}")
    t1 = time.perf_counter()
    restored = crypto.decrypt(KEY, blob, f"file:{record_id}")
    t2 = time.perf_counter()

    meta = {
        "name": name, "patient_ref": patient_ref, "kind": kind,
        "width": picture.width if picture else None,
        "height": picture.height if picture else None,
        "encrypt_ms": (t1 - t0) * 1000, "decrypt_ms": (t2 - t1) * 1000,
        "sha256": hashlib.sha256(data).hexdigest(),
        "sha_match": hashlib.sha256(restored).digest() == hashlib.sha256(data).digest(),
        "mse": None, "psnr": None,
    }
    if picture:
        import numpy as np
        again = images.load(restored)[1]
        meta["mse"], meta["psnr"] = metrics.mse_psnr(np.asarray(picture), np.asarray(again))

    sealed = crypto.encrypt(KEY, json.dumps(meta).encode(), f"meta:{record_id}")
    store.add(record_id, owner, len(data), sealed, blob)
    return record_id


def check_room(owner):
    store.purge()
    if store.count(owner) >= storage.PER_VISITOR:
        raise HTTPException(429, f"You have {storage.PER_VISITOR} files stored. Delete one, then upload again.")


def home_page(request, error=None, status_code=200):
    store.purge()
    rows = []
    for row in store.list(request.state.owner):
        try:
            rows.append({"id": row["id"], "created": row["created"], "size": row["size"], **read_meta(row)})
        except InvalidTag:
            continue          # written with an older key
    return page(request, "home.html", status_code, records=rows, samples=images.SAMPLES, error=error)


def safe_download(data: bytes, filename: str) -> Response:
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})


# ---------- upload and records ----------

@app.get("/")
def home(request: Request):
    return home_page(request)


@app.post("/upload")
async def upload(request: Request):
    too_big = "The file is larger than 10 MB. Choose a smaller one."
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_UPLOAD + 64 * 1024:
        return home_page(request, too_big, 413)
    async with request.form(max_files=1, max_fields=5) as form:
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            return home_page(request, "Choose a file first.", 400)
        data = await file.read(MAX_UPLOAD + 1)
        name = Path(file.filename.replace("\\", "/")).name[:120] or "image"
        patient_ref = str(form.get("patient_ref", "")).strip()[:40]
    if len(data) > MAX_UPLOAD:
        return home_page(request, too_big, 413)
    owner = request.state.owner
    try:
        await run_in_threadpool(check_room, owner)
        record_id = await run_in_threadpool(save_upload, owner, name, patient_ref, data)
    except images.BadImage as e:
        return home_page(request, str(e), 400)
    return RedirectResponse(f"/records/{record_id}", status_code=303)


@app.post("/sample/{name}")
def use_sample(request: Request, name: str):
    if name not in images.SAMPLES:
        raise HTTPException(404, "There is no sample with that name.")
    check_room(request.state.owner)
    record_id = save_upload(request.state.owner, f"{name}-sample.png", "TEST-001", images.sample(name))
    return RedirectResponse(f"/records/{record_id}", status_code=303)


def record_page(request, row, tamper=None):
    meta, data = open_record(row)
    stats = None
    picture = images.load(data)[1]
    if picture:
        stats = metrics.analyse(picture)
    return page(request, "record.html", record={"id": row["id"], "size": row["size"],
                "created": row["created"], "stored": len(row["data"]), **meta},
                stats=stats, tamper=tamper, preview_hex=row["data"][:96].hex(" "))


@app.get("/records/{record_id}")
def record(request: Request, record_id: str):
    return record_page(request, find(request, record_id))


@app.get("/records/{record_id}/{view}.png")
def record_image(request: Request, record_id: str, view: str):
    if view not in ("original", "encrypted"):
        raise HTTPException(404, "There is no such view.")
    picture = images.load(open_record(find(request, record_id))[1])[1]
    if picture is None:
        raise HTTPException(404, "This file has no preview.")
    if view == "encrypted":
        picture = metrics.encrypted_view(picture)
    return Response(images.png_bytes(picture, sharp=view == "encrypted"), media_type="image/png")


@app.get("/records/{record_id}/download")
def download(request: Request, record_id: str):
    meta, data = open_record(find(request, record_id))
    return safe_download(data, meta["name"])


@app.get("/records/{record_id}/download-encrypted")
def download_encrypted(request: Request, record_id: str):
    row = find(request, record_id)
    return safe_download(row["data"], f"{record_id}.enc")


@app.post("/records/{record_id}/tamper")
def tamper_test(request: Request, record_id: str):
    """Change one bit in a copy of the ciphertext and try to decrypt it."""
    row = find(request, record_id)
    copy = bytearray(row["data"])
    position = crypto.NONCE_LEN + secrets.randbelow(len(copy) - crypto.NONCE_LEN)
    copy[position] ^= 1
    try:
        crypto.decrypt(KEY, bytes(copy), f"file:{record_id}")
        result = {"rejected": False, "position": position}
    except InvalidTag:
        result = {"rejected": True, "position": position}
    return record_page(request, row, tamper=result)


@app.post("/records/{record_id}/delete")
def delete(request: Request, record_id: str):
    find(request, record_id)
    store.delete(record_id, request.state.owner)
    return RedirectResponse("/", status_code=303)


# ---------- performance ----------

def load_benchmark(owner):
    sealed = store.get_benchmark(owner)
    if not sealed:
        return None
    try:
        return json.loads(crypto.decrypt(KEY, sealed, f"bench:{owner}"))
    except InvalidTag:
        return None


@app.get("/performance")
def performance(request: Request):
    return page(request, "performance.html", result=load_benchmark(request.state.owner),
                repeats=metrics.REPEATS)


@app.post("/performance/run")
def run_performance(request: Request):
    owner = request.state.owner
    if not benchmark_lock.acquire(blocking=False):
        raise HTTPException(429, "Another measurement is running. Try again in a minute.")
    try:
        rows = [metrics.measure(KEY, f"Synthetic {s} × {s}", metrics.synthetic(s)) for s in metrics.SIZES]
        for row in store.list(owner)[:10]:
            meta, data = open_record(store.get(row["id"], owner))
            rows.append(metrics.measure(KEY, meta["name"], data))
    finally:
        benchmark_lock.release()
    result = {"rows": rows, "machine": metrics.machine(), "when": time.time()}
    store.save_benchmark(owner, crypto.encrypt(KEY, json.dumps(result).encode(), f"bench:{owner}"))
    return RedirectResponse("/performance", status_code=303)


@app.get("/performance.csv")
def performance_csv(request: Request):
    result = load_benchmark(request.state.owner)
    if not result:
        raise HTTPException(404, "Run the measurements first, then download the results.")
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=[*result["rows"][0], *result["machine"]])
    writer.writeheader()
    for row in result["rows"]:
        label = row["label"]
        if label.startswith(("=", "+", "-", "@")):      # stop spreadsheet formulas
            row = {**row, "label": "'" + label}
        writer.writerow({**row, **result["machine"]})
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="medcrypt-performance.csv"'})


@app.get("/healthz")
def health():
    return JSONResponse({"ok": True})
