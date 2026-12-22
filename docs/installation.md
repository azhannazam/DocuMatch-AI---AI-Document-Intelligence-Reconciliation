# Installing DocuMatch AI

DocuMatch AI runs on your own computer. Nothing is sent to the internet: the language model runs in
[Ollama](https://ollama.com), and text recognition (PaddleOCR, with Tesseract as a fallback) runs locally.

There are two ways to run it:

- **Path A, Docker** (recommended for trying it out): two containers, started with one command.
- **Path B, native**: Python and Node.js on the computer itself, for development.

Both use Ollama installed on the computer.

## What was tested

| Platform | Path A, Docker | Path B, native |
|---|---|---|
| Windows 11, Docker Desktop (Engine 29.10, WSL 2), Ollama 0.40 | Tested, December 2026 | Used throughout development |
| macOS | Not tested | Not tested |
| Linux | Not tested | Not tested |

The macOS and Linux instructions below follow Docker's and Ollama's documented behaviour but have not been run. On
Windows, the Docker commands in this guide were run with a separate project name (`-p`), env file (`--env-file`),
volume and port, so as not to touch an existing installation; they are otherwise the same.

## Prerequisites

| Item | Notes |
|---|---|
| Operating system | Windows 10/11, macOS or Linux |
| Memory | 16 GB recommended for the default 7B model; 8 GB works with a 3B model (slower, less accurate) |
| Disk | About 15 GB free: the model (about 5 GB), the Docker images (about 2.7 GB) and your documents |
| Ollama | Installed on the computer, with the model pulled once (needs the internet) |
| Docker Desktop, or Docker Engine with Compose | Path A only |
| Python 3.11 or newer, Node.js 22 or newer, Git | Path B only |
| Tesseract | Path B only: `winget install UB-Mannheim.TesseractOCR`, `brew install tesseract`, `sudo apt install tesseract-ocr` |

Install Ollama, then pull the model once:

```
ollama pull qwen2.5:7b
```

## Path A: Docker

### 1. Get the code and the settings

```
git clone https://github.com/azhannazam/DocuMatch-AI---AI-Document-Intelligence-Reconciliation.git documatch-ai
cd documatch-ai
cp .env.example .env
```

On Windows PowerShell use `Copy-Item .env.example .env`. Every setting has a working default; `.env` is where you
change the port (`FRONTEND_PORT`, default 3000) or open the app to phones (`HOST`, see
[Phone access](#phone-access)).

Compose takes a variable from your shell before `.env`. Some shells and tools set `HOST` themselves (tcsh sets it to
the computer's name; some Node.js setups to `0.0.0.0`), which would change where the app listens. Check with
`docker compose config | grep host_ip` (PowerShell: `docker compose config | Select-String host_ip`): it should show
`127.0.0.1` unless you chose otherwise.

### 2. Make Ollama reachable from the container

Inside a container, `localhost` is the container itself, so the backend reaches Ollama on the computer as
`http://host.docker.internal:11434`. This is the default (`DOCKER_OLLAMA_BASE_URL`); Docker Compose ignores the
`OLLAMA_BASE_URL` in `.env`, which is for the native run.

- **Windows and macOS (Docker Desktop):** nothing to do. Docker Desktop forwards `host.docker.internal` to the
  computer, and Ollama's default address (`127.0.0.1:11434`) works. Tested on Windows 11.
- **Linux:** `host.docker.internal` is mapped to the Docker bridge (`extra_hosts: host-gateway` in
  `docker-compose.yml`), but Ollama listens on `127.0.0.1` only, which the container cannot reach. Either let Ollama
  listen on all interfaces and allow only the Docker bridge in the firewall:

  ```
  sudo systemctl edit ollama.service
  #   [Service]
  #   Environment="OLLAMA_HOST=0.0.0.0"
  sudo systemctl restart ollama
  ```

  or run Ollama in a container instead, with the `ollama` profile below. Not tested.

**Ollama in a container (optional, `ollama` profile).** For those who prefer not to install Ollama. It is CPU-only on
macOS, and a GPU needs extra Docker setup on Windows and Linux, so it is slower than Ollama on the computer. In `.env`
set `DOCKER_OLLAMA_BASE_URL=http://ollama:11434`, then:

```
docker compose --profile ollama up --build -d
docker compose exec ollama ollama pull qwen2.5:7b
```

The model is kept in the Docker volume `documatch-ollama`. The profile's configuration was checked
(`docker compose --profile ollama config`), but it was not run: the test machine uses Ollama on the computer.

### 3. Build and start

Docker Desktop (or the Docker Engine) and Ollama must be running. Without Ollama the app starts, but its status is
`degraded` and documents wait.

```
docker compose up --build -d --wait
```

The first build downloads the base images, the Python packages and the PaddleOCR models; it took about 3.5 minutes on
the test machine (16 CPUs, fast connection). Later builds after a code change take seconds. `--wait` returns once both
containers report healthy.

```
docker compose ps
```

should show `backend` and `frontend` as `Up ... (healthy)`. Only the frontend publishes a port: by default
`127.0.0.1:3000`, this computer only. The backend container is reached through the frontend.

### 4. Create the administrator

Open <http://localhost:3000>. The first visit asks for the administrator account. Create it before opening the app to
the network (see [Phone access](#phone-access)).

### 5. Optional: demo data

```
docker compose exec backend python scripts/seed_demo.py
```

This loads the synthetic documents in `sample-data/` (20 invoices, 5 receipts, a bank statement and an Excel
transaction listing) into a batch named "Demo", owned by the first administrator, and the running app processes them:
27 files took about 2 minutes on the test machine. Open the batch, confirm the listing's columns when asked, then run
matching. A second run changes nothing. `--username NAME` picks another administrator.

### Where the data is

The database, uploaded files, exports and logs are in the Docker volume **`documatch-data`**, mounted at `/app/data`.
It survives `docker compose down`, restarts and rebuilds; only `docker compose down --volumes` deletes it.

A named volume is used rather than the `./data` folder because SQLite (in WAL mode) needs file locks and shared memory
that the Docker Desktop file share on Windows and macOS does not provide reliably, and because it keeps the container's
data apart from the native run's `data/` folder.

**Linux: the data in a folder instead.** On Linux a bind mount is a normal folder, so it is safe. Create
`docker-compose.override.yml` next to `docker-compose.yml`:

```yaml
services:
  backend:
    volumes:
      - ./data:/app/data
```

The container runs as user 1000, which must be able to write to the folder: `mkdir -p data && sudo chown 1000:1000
data`. Do not run the native app on the same folder at the same time. Not tested on Linux.

## Path B: native

### Windows

From the repository folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

`setup.ps1` creates `backend\.venv`, installs the backend with PaddleOCR (about 1 GB; add `-SkipOcr` to use Tesseract
only), downloads the OCR models, creates `.env` from `.env.example`, and installs the frontend. `dev.ps1` starts the
backend on `127.0.0.1:8000` and the frontend on <http://localhost:3000>; Ctrl+C stops both.

### macOS and Linux

```
make setup
make dev-backend      # first terminal
make dev-frontend     # second terminal
```

Then open <http://localhost:3000>. Not tested on macOS or Linux.

### Data

The native app keeps its data in `data/` in the repository folder (`DATA_DIR` in `.env`).

## First run and the administrator

The first visit to the app asks for the administrator account. On the native path it can also be created from the
command line:

```
backend/.venv/Scripts/python scripts/create_admin.py     # Windows
backend/.venv/bin/python scripts/create_admin.py         # macOS and Linux
```

The administrator then adds reviewers and viewers on the Users page.

## Checking the installation

The health endpoint, through the frontend, works for both paths:

```
curl http://localhost:3000/api/v1/health
```

The answer on the test machine (Docker):

```json
{"status":"ok","db":"ok","ollama":"ok","model":"qwen2.5:7b","model_present":true,"ocr":{"paddleocr":true,"tesseract":true},"max_upload_mb":25}
```

- `"status":"degraded"` with `"ollama":"unavailable"`: the app works, but documents wait until Ollama is reachable
  (see [Troubleshooting](#troubleshooting)).
- `"model_present":false`: run `ollama pull qwen2.5:7b`.
- `"paddleocr":false`: scans are read with Tesseract only.

`scripts/check_env.py` checks Python, Node.js (not in the container), Tesseract, PaddleOCR and its models, Ollama and
the model, and free disk space:

```
docker compose exec backend python scripts/check_env.py     # Docker
backend\.venv\Scripts\python scripts\check_env.py          # native, Windows
backend/.venv/bin/python scripts/check_env.py                # native, macOS and Linux
```

The tests: `scripts\check.ps1` on Windows, or `make lint` and `make test`.

## Offline use

After the installation, nothing needs the internet:

- The Docker image contains the PaddleOCR models; they are downloaded while the image is built, never at run time. On
  the test machine the backend container was started on a Docker network with no route out: it started, reported
  healthy, and read a scanned receipt with PaddleOCR.
- On the native path, `scripts/download_models.py` (run by `setup.ps1` and `make setup`) downloads the models once;
  `check_env.py` reports whether they are present. Then set `HF_HUB_OFFLINE=1` in `.env`.
- Ollama keeps the model on disk after `ollama pull`.
- The web page's font is part of the app, and its Content-Security-Policy allows no resources from other hosts.

Disconnecting the test machine from the internet completely, with the whole flow, is still to be done by the owner.

## Phone access

The app can be opened from a phone on the same Wi-Fi. On the Docker path set `HOST=0.0.0.0` in `.env` and run
`docker compose up -d` again; on the native path run `scripts\dev.ps1 -Lan`. Create the administrator first. Details,
the firewall and the limitations: [phone-access.md](phone-access.md).

## Updating

```
git pull
docker compose up --build -d --wait
```

The data volume is kept, and the database is migrated when the backend starts. On the native path: `git pull`, run
`scripts\setup.ps1` (or `make setup`) again, then start the app.

## Backing up and restoring

**Docker.** Stop the backend so that the database is not being written, then copy the volume into a file in the
current folder. The commands use the backend image itself, so nothing is downloaded, and Compose finds the volume
even if you renamed it with `DATA_VOLUME`:

```
docker compose stop backend
docker compose run --rm --no-deps --user root -v "${PWD}:/backup" backend tar czf /backup/documatch-backup.tgz -C /app/data .
docker compose start backend
```

To restore, into the same or a new installation:

```
docker compose down
docker volume rm documatch-data
docker compose up --no-start
docker compose run --rm --no-deps --user root -v "${PWD}:/backup" backend tar xzf /backup/documatch-backup.tgz -C /app/data
docker compose up -d --wait
```

If you set `DATA_VOLUME`, use that name in `docker volume rm`. `up --no-start` lets Compose create the empty volume, so it is recognised as its own. Sessions stay valid, because the
backup includes the key that signs them.

`${PWD}` works in PowerShell and in macOS and Linux shells. In Git Bash on Windows, put `MSYS_NO_PATHCONV=1` before
`docker compose run`, or Git Bash rewrites the `/app/data` and `/backup` paths. The archive keeps the file owners (user 1000), so
the restored files belong to the container's user.

**Native.** Stop the app and copy the `data/` folder.

The backup contains `secret.key`, which signs the sessions, and everything uploaded. Keep it private.

## Uninstalling

**Docker:**

```
docker compose down --volumes --rmi local
```

removes the containers, the network, the data volume (all documents and the database) and the two images built here.
Leave out `--volumes` to keep the data. Then delete the repository folder. If you used the `ollama` profile, add
`--profile ollama` to remove its volume of models too.

**Native:** stop the app and delete the repository folder, which contains `backend/.venv`, `frontend/node_modules` and
`data/`. PaddleOCR's models are in `.paddlex` in your home folder. Ollama and its models are removed with Ollama's own
uninstaller.

## Troubleshooting

| Problem | What to do |
|---|---|
| Port 3000 is in use | Set `FRONTEND_PORT=3001` (or another) in `.env` and run `docker compose up -d` again. |
| `"ollama":"unavailable"` in Docker | Check that Ollama runs on the computer (`ollama list`). On Linux see [step 2](#2-make-ollama-reachable-from-the-container). With the `ollama` profile, set `DOCKER_OLLAMA_BASE_URL=http://ollama:11434`. |
| Documents stay "Queued" | Ollama is unreachable or the model is missing. They are processed once it is back; failed ones can be reprocessed from the document page. |
| `docker compose ps` shows the backend as `unhealthy` | `docker compose logs backend` shows why. |
| `python: can't open file '/app/backend/C:/Program Files/Git/...'` | Git Bash rewrote a path. Use a relative path (`python scripts/seed_demo.py`) or PowerShell, or put `MSYS_NO_PATHCONV=1` before the command. |
| The build fails while downloading | The first build needs the internet (Python packages, PaddleOCR models). Run it again. |
| The backend image is too large | It is about 2.6 GB with PaddleOCR. Set `WITH_PADDLEOCR=0` in `.env` and run `docker compose up --build -d` for a 0.8 GB image; scans are then read with Tesseract only. |
| Processing is slow | The 7B model on a CPU takes several seconds a page. A GPU helps; a smaller model (`OLLAMA_MODEL=qwen2.5:3b`, after `ollama pull`) is faster but less accurate. |
| The phone cannot open the app | See [phone-access.md](phone-access.md#firewall). |
