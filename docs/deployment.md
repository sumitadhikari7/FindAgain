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

## Run the public demo on a separate host

Build the frontend and prepare the same OCR and local model dependencies as for private use. For a public deployment, use a dedicated Linux VM or service account with access only to the application, built frontend, model files, and a writable temporary directory. Keep the private workspace, documents, databases, backups, and uploads outside that environment.

```bash
npm --prefix frontend ci
npm --prefix frontend run build

HF_HUB_OFFLINE=1 FINDAGAIN_ANSWER_MODEL=qwen2.5:0.5b \
python -m uvicorn demo.server:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

The demo regenerates the six synthetic documents on startup, precomputes their passage embeddings, and opens the resulting SQLite catalog read-only for requests. It uses its own temporary path and cleans it up on normal shutdown. The browser exposes search, Answer mode, and the sample documents. Uploads, renames, and deletion are blocked in the service, and the API rejects access to document IDs outside the fixture.

The demo has a server-wide budget of 90 API calls per minute and four answer calls per minute. It admits one search, answer, or page render at a time. Answer bodies can be up to 4 KiB and must arrive within five seconds. Use a single application worker to keep these limits and model usage consistent. At the HTTPS gateway, enforce per-client rates, connection limits, request-size limits, and a read timeout sized for slow inference. Forward to `127.0.0.1:8000` with `Host: 127.0.0.1`. Expose only the HTTPS gateway. Keep both Uvicorn and Ollama on loopback.

Suggested demo queries are **Compressor X7 filter inspection**, **Where do I return borrowed gear?**, and **When does the maintenance hall close on Saturdays?** The second query searches a PNG notice indexed with OCR. The answer to the third query links to an underline in the handbook PDF.

Guest session state lives in the browser. The shared server holds only the fixed corpus and handles queries transiently. Configure the gateway to omit access logs or to redact query strings and bodies. For private hosting, grant access to the trusted operator through SSH or an authenticated gateway. For public user uploads in a future service, add authentication, per-file authorization, separate user-owned storage, quotas, and isolated parser workers. [OWASP file upload controls](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html)

## Sizing and release checks

The benchmark ran on an Intel Core i5-1135G7 with 4 physical cores, 8 logical CPUs, and about 7 GiB of usable RAM. The Python benchmark peaked at 595.4 MiB during retrieval and 805.6 MiB during the combined RAG and verification run. Sampled Ollama peaks were 1,062.8 MiB for Qwen 0.5B and 1,732.1 MiB for Qwen 1.5B. These are process measurements on a six-document corpus. OS, frontend build, temporary files, extraction, and larger catalogs require additional headroom. See [the benchmark methodology](../evaluation/README.md).

A 4-vCPU, 8-GiB Linux VM with local SSD storage is a starting point for the single-worker demo with 0.5B. Measure concurrent traffic, throttling, model reload time, total process and system memory, and proxy timeouts on the actual host. For a private library, give uploads and backups a separate persistent volume and measure indexing on representative documents.

The local audit covered both production entry points, desktop and mobile browser layouts, and the read-only demo boundary. The release target still needs gateway, TLS, and load tests. Audit the npm lockfile and the resolved Python environment in the release build. Keep installer tooling current before resolving dependencies. The measured local environment used pip 26.3.1 and setuptools 84.2.1 after updating two flagged packages and rerunning the advisory scan.
