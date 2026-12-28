# Deploy FindAgain on a private host

FindAgain uses a single SQLite catalog with a shared file library. The current application is suitable for a private, single-operator deployment on a Linux VM or workstation. Public or multi-user hosting needs authentication, per-user authorization, and operational limits before launch.

## Prepare the host

1. Install a supported Python runtime, Node.js and npm, English Tesseract data, and Ollama. Set up the Python dependencies and download the local models using [the README](../README.md). Check CPU, RAM, and disk usage with your intended documents, including scanned PDFs.
2. Build the frontend from the lockfile with `npm --prefix frontend ci` and `npm --prefix frontend run build`. Use the resulting `frontend/dist` directory at runtime.
3. Keep the database, uploads, and model cache on persistent storage. The API stores browser uploads in an `uploads` directory beside the configured database. CLI records use absolute paths, so move the original files to their expected locations or index them again after migrating. Protect the data directory with OS permissions and back up SQLite consistently with the uploaded files.
4. Keep Ollama on `127.0.0.1:11434`. The backend connects to that address directly. Run both services as non-root users, with supervised restarts.

## Run the production build

From the project root, with the virtual environment active and the model downloads complete:

```bash
FINDAGAIN_FRONTEND_DIR=frontend/dist \
HF_HUB_OFFLINE=1 \
python -m uvicorn findagain.api:app --host 127.0.0.1 --port 8000 --no-access-log
```

The same server serves the built React interface and its API. Use [the environment example](../.env.example) as a starting point for shell configuration. Set the static directory to the generated frontend directory. Use one worker initially because each worker can load its own model copies.

On a private VM, forward the loopback port through SSH:

```bash
ssh -N -L 8000:127.0.0.1:8000 user@your-private-host
```

Open `http://127.0.0.1:8000` on your workstation. A private HTTPS gateway is another option when it authenticates access to the entire site and forwards to the backend with a permitted upstream Host header. [FastAPI deployment concepts](https://fastapi.tiangolo.com/deployment/concepts/)

## Security and operational limits

- Every client that can reach the API shares the same library. The loopback Host allowlist and upload header provide request checks. User authentication and file-level authorization would need separate implementation for shared hosting.
- Uploads use an extension allowlist, a 25 MiB per-file limit, image signature checks, and a dedicated upload directory. The size check happens after multipart parsing. If you use a gateway, configure a request-body limit with room for multipart overhead and enforce request rate and concurrency limits there.
- PDF extraction, OCR, and inference use CPU and memory. Resource exhaustion and malicious content remain concerns for public uploads. Public deployment needs parser isolation, processing budgets, and an upload policy.
- Original files and extracted text stay on the configured host. Search query strings and PDF passage parameters can contain document text. Keep access logging disabled or redact query strings in any proxy logs. Protect backups with the same access controls as the originals.
- The dependency manifests include Python version ranges. For a repeatable release, resolve and record the tested Python environment and audit it on the deployment target. The npm lockfile pins the frontend dependency graph.
- Verify restart recovery, backups, and the application with representative files before operating the service. Hosting, authentication, TLS, and load testing require validation on the target infrastructure.

## Smoke test

Check the home page and `/openapi.json`, then upload a nonsensitive PDF and screenshot. Verify exact and paraphrased searches, a PDF citation underline, rename and removal, and a narrow browser viewport. With Ollama running, try Answer mode and check the result against the cited text.
