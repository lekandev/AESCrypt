import io
import os
import re
import tempfile

os.environ["MEDCRYPT_DATA"] = tempfile.mkdtemp()

import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient
from PIL import Image

from app import crypto, images, main, metrics


def client():
    return TestClient(main.app)


def png(colour=(10, 120, 200), size=(64, 48), fmt="PNG"):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, fmt)
    return out.getvalue()


def upload(c, data, name="scan.png", ref="SECRET-REF"):
    return c.post("/upload", files={"file": (name, data)}, data={"patient_ref": ref},
                  follow_redirects=False)


def test_encrypt_round_trip_and_context_binding():
    key = os.urandom(32)
    blob = crypto.encrypt(key, b"pixels" * 100, "a")
    assert crypto.decrypt(key, blob, "a") == b"pixels" * 100
    assert crypto.encrypt(key, b"pixels" * 100, "a") != blob
    for bad_key, bad_blob, context in [(os.urandom(32), blob, "a"), (key, blob, "b"),
                                       (key, blob[:-1], "a")]:
        with pytest.raises(InvalidTag):
            crypto.decrypt(bad_key, bad_blob, context)


@pytest.mark.parametrize("name,data", [("scan.png", png()), ("scan.jpg", png(fmt="JPEG"))])
def test_upload_view_and_download(name, data):
    c = client()
    response = upload(c, data, name)
    assert response.status_code == 303
    url = response.headers["location"]
    page = c.get(url)
    assert page.status_code == 200 and "Yes, identical" in page.text
    assert "Infinite (no difference)" in page.text
    assert c.get(url + "/download").content == data
    assert data not in c.get(url + "/download-encrypted").content
    for view in ("original", "encrypted"):
        assert c.get(f"{url}/{view}.png").headers["content-type"] == "image/png"


def test_nothing_readable_is_stored():
    c = client()
    data = png()
    upload(c, data, "Jane Doe chest.png", "MRN-998877")
    raw = b"".join(p.read_bytes() for p in main.DATA_DIR.glob("medcrypt.db*"))
    assert b"Jane Doe" not in raw and b"MRN-998877" not in raw and data not in raw


def test_other_browsers_cannot_see_or_delete():
    owner, stranger = client(), client()
    url = upload(owner, png()).headers["location"]
    for path in ("", "/download", "/download-encrypted", "/original.png"):
        assert stranger.get(url + path).status_code == 404
    assert stranger.post(url + "/delete").status_code == 404
    assert "scan.png" not in stranger.get("/").text
    assert owner.get(url).status_code == 200


def test_tamper_and_delete():
    c = client()
    url = upload(c, png()).headers["location"]
    assert "Decryption was refused" in c.post(url + "/tamper").text
    assert c.get(url).status_code == 200                      # the stored file is untouched
    c.post(url + "/delete")
    assert c.get(url).status_code == 404


def test_samples():
    c = client()
    for name in images.SAMPLES:
        assert c.post(f"/sample/{name}").status_code == 200
    assert c.post("/sample/nope").status_code == 404


@pytest.mark.parametrize("data,status", [(b"not an image", 400), (png(size=(4, 4)), 400),
                                         (png(fmt="GIF"), 400),
                                         (b"x" * (main.MAX_UPLOAD + 1), 413),
                                         (b"x" * (main.MAX_UPLOAD + 100_000), 413)])
def test_bad_uploads_are_rejected(data, status):
    assert upload(client(), data).status_code == status


def test_missing_file():
    assert client().post("/upload", data={"patient_ref": "x"}).status_code == 400


def test_dicom_without_preview_is_still_encrypted():
    c = client()
    data = bytes(128) + b"DICM" + os.urandom(500)
    url = upload(c, data, "scan.dcm").headers["location"]
    assert "cannot be previewed" in c.get(url).text
    assert c.get(url + "/download").content == data
    assert c.get(url + "/original.png").status_code == 404


def test_metrics_behave_as_reported():
    stats = metrics.analyse(images.load(images.sample("head"))[1])
    assert stats["encrypted"]["entropy"] > 7.99
    assert abs(stats["encrypted"]["horizontal"]) < 0.02
    assert stats["original"]["horizontal"] > 0.9
    assert 99.5 < stats["fresh"][0] < 99.7 and 25 < stats["fresh"][1] < 40
    assert stats["reused"][0] < 0.01                          # one byte only


def test_performance_and_csv(monkeypatch):
    monkeypatch.setattr(metrics, "SIZES", [64])
    c = client()
    assert c.get("/performance.csv").status_code == 404
    upload(c, png(), "=cmd.png")
    page = c.post("/performance/run")
    assert page.status_code == 200 and "Synthetic 64" in page.text
    rows = c.get("/performance.csv").text.splitlines()
    assert len(rows) == 3 and "'=cmd.png" in rows[2]


def test_server_key_setting(monkeypatch, tmp_path):
    monkeypatch.setenv("MEDCRYPT_KEY", "short")
    with pytest.raises(RuntimeError):
        crypto.load_key(tmp_path)
    monkeypatch.setenv("MEDCRYPT_KEY", "k" * 44)
    assert len(crypto.load_key(tmp_path)) == 32 and not (tmp_path / "secret.key").exists()
