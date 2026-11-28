# Swivel Books (`swivel-books`)

> **Autonomous Month-End Browser Reconciliation & Owner Books Assistant**

One-command launcher for Swivel. Bootstraps the pinned Python release (`v0.1.0`) into a local managed folder (`~/.swivel/app`) and runs it seamlessly cross-platform without manual cloning or dependency setup.

---

## One-Command Quickstart

Run directly with `npx` (requires Node.js >= 18 and Python >= 3.11):

```bash
# Launch the owner-facing books assistant and statement printer
npx swivel-books assistant
```

Or install globally:

```bash
npm install -g swivel-books
swivel assistant
```

---

## Available Commands

| Command | Description |
| :--- | :--- |
| `npx swivel-books assistant` | Launch the Books Assistant web UI at `http://localhost:8010` (supports `--host` and `--port`). |
| `npx swivel-books demo` | Run the live autonomous reconciliation browser demo across 3 vendor portals (`GEMINI_API_KEY` required). |
| `npx swivel-books intake ...` | Ingest and screen vendor invoice emails (`src.intake.email_intake`). |
| `npx swivel-books receipt ...` | Ingest paper receipt photos through Gemini vision and policy gates (`src.intake.receipt_intake`). |
| `npx swivel-books update` | Force a re-download and re-bootstrap of the pinned release (`v0.1.0`). |
| `npx swivel-books version` | Print launcher version, pinned app tag, and managed directory path. |

---

## Architecture & How It Works

This npm package is an intentional **thin Node launcher** only:
1. On first run, it downloads the verified release tarball ([`v0.1.0`](https://github.com/mcpmessenger/swivel/releases/tag/v0.1.0)) from GitHub.
2. It extracts the code into `~/.swivel/app/`, provisions an isolated Python virtual environment (`.venv`), and installs required dependencies.
3. **Lazy Browser Setup**: Playwright Chromium is only installed if you run `swivel demo`—the assistant, email intake, and receipt intake never download browser binaries.
4. **Zero Key Storage**: If a live command requires `GEMINI_API_KEY`, Swivel verifies the environment variable is present. It never prompts for or stores API credentials.

For local development or hackathon evaluation, clone the source repository:

```bash
git clone https://github.com/mcpmessenger/swivel.git
```
