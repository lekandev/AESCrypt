# MedCrypt

A small FastAPI app that encrypts medical images with AES-256-GCM and measures
how it performs. No accounts are needed.

**For demonstration only. Do not upload real patient records.**

## Run it on your computer

Needs Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 and click **Head CT sample**.

Run the tests:

```bash
pip install -r requirements-dev.txt
python -m pytest
```

## Deploy on Render (free)

1. Put this folder in a GitHub repository.
2. In Render, choose **New > Blueprint** and select the repository.
3. Apply. `render.yaml` creates the service and generates the encryption key.

On the free plan the app sleeps after 15 minutes without visitors and takes about
a minute to wake. Uploaded files are lost when it sleeps, restarts or redeploys,
which is acceptable because this app only keeps them for 24 hours anyway. The
free server is slow, so take your report measurements on your own computer.

## How it maps to the project objectives

| Objective | Where |
|---|---|
| Upload and handle medical images | Home page and file pages (`app/main.py`, `app/storage.py`, `app/images.py`) |
| Implement AES-256 | `app/crypto.py` |
| Evaluate performance | Performance page and file statistics (`app/metrics.py`) |

## How the encryption works

- One 256-bit server key. Locally it is created in `data/secret.key`; online it
  is derived from the `MEDCRYPT_KEY` environment variable. If the key is lost,
  stored files cannot be recovered.
- A new random 96-bit nonce for every encryption.
- The record ID is authenticated with each file, so ciphertext moved to another
  record is rejected. Any changed bit is also rejected.
- File contents, file names and patient IDs are stored only as ciphertext.

## Notes for Chapters 3 and 4

- **Times:** mean and standard deviation of 30 runs. Key loading, database and
  network time are not included.
- **CPU:** process CPU time divided by elapsed time, as a share of one core.
- **Peak memory:** memory traced by Python during one encryption and decryption.
- **Entropy and correlation:** calculated on 8-bit greyscale pixels encrypted
  with a throwaway key. Large images are sampled for correlation.
- **NPCR and UACI:** with a new nonce each time, scores near 99.6% and 33.5% are
  expected for any two ciphertexts. They do not show that a one-pixel change
  spreads. The reused-nonce row shows that it does not.

## Limits

- No sign-in. Each browser sees only its own files, tracked by a cookie. State in
  your report that user authentication is outside the scope of the study.
- The server holds the key, so whoever controls the server can read the files.
- 10 MB per file, 4096 x 4096 pixels, 20 files per browser.
- DICOM files are always encrypted; previews work only for formats `pydicom` can
  decode without extra plugins.
