#!/usr/bin/env node

/**
 * Swivel Launcher: Thin Node launcher that bootstraps and runs the pinned Swivel Python release.
 */

const fs = require('fs');
const path = require('path');
const os = require('os');
const https = require('https');
const http = require('http');
const { execSync, spawn, spawnSync } = require('child_process');

const PINNED_TAG = 'v0.1.0';
const LAUNCHER_VERSION = '0.1.0';
const TARBALL_URL = `https://github.com/mcpmessenger/swivel/archive/refs/tags/${PINNED_TAG}.tar.gz`;
const MANAGED_DIR = path.join(os.homedir(), '.swivel', 'app');

function printUsage() {
  console.log(`
Swivel Launcher (${LAUNCHER_VERSION}) - Pinned Release: ${PINNED_TAG}
Managed install directory: ${MANAGED_DIR}

Usage:
  npx swivel-books <command> [options]
  swivel <command> [options]

Commands:
  setup                             Interactive first-run wizard to connect your books inbox
  assistant [--host H] [--port P]   Launch the Swivel Owner Assistant web interface (default: http://127.0.0.1:8010)
  demo                              Run the live autonomous reconciliation browser demo
  intake [args...]                  Run the email intake pipeline
  receipt [args...]                 Run the paper receipt photo intake pipeline
  update                            Force re-bootstrap of the pinned Python release (${PINNED_TAG})
  version                           Display launcher and pinned app versions
  help                              Display this help message

Environment:
  GEMINI_API_KEY                    Required for live model calls (e.g. 'swivel demo').
                                    Swivel never prompts for or stores API keys.
`);
}

function findPython() {
  const isWin = process.platform === 'win32';
  const candidates = isWin
    ? [['python', []], ['py', ['-3']], ['python3', []]]
    : [['python3', []], ['python', []]];

  for (const [bin, baseArgs] of candidates) {
    try {
      const res = spawnSync(bin, [...baseArgs, '-c', 'import sys; print(sys.version_info[0], sys.version_info[1])'], {
        encoding: 'utf8',
        windowsHide: true,
      });
      if (res.status === 0 && res.stdout) {
        const parts = res.stdout.trim().split(/\s+/).map(Number);
        const major = parts[0];
        const minor = parts[1];
        if (major === 3 && minor >= 11) {
          return { bin, baseArgs };
        }
      }
    } catch {
      // candidate failed or not found, try next
    }
  }

  // Not found or < 3.11
  console.error('\nError: Python >= 3.11 was not found on your system.');
  console.error('Swivel requires Python 3.11 or higher to run.');
  console.error('\nPlease install Python 3.11+ from the official source:');
  if (process.platform === 'win32') {
    console.error('  Windows: https://www.python.org/downloads/windows/');
    console.error('  Or via winget: winget install Python.Python.3.11');
  } else if (process.platform === 'darwin') {
    console.error('  macOS: https://www.python.org/downloads/macos/');
    console.error('  Or via Homebrew: brew install python@3.11');
  } else {
    console.error('  Linux: https://www.python.org/downloads/source/');
    console.error('  Or via apt: sudo apt install python3.11 python3.11-venv');
  }
  process.exit(1);
}

function getVenvPython(appDir) {
  const isWin = process.platform === 'win32';
  return isWin
    ? path.join(appDir, '.venv', 'Scripts', 'python.exe')
    : path.join(appDir, '.venv', 'bin', 'python');
}

function downloadTarball(url, destPath, maxRedirects = 10) {
  return new Promise((resolve, reject) => {
    if (maxRedirects < 0) {
      return reject(new Error('Too many HTTP redirects downloading Swivel release tarball.'));
    }

    const client = url.startsWith('https') ? https : http;
    client.get(url, (res) => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
        let redirectUrl = res.headers.location;
        if (!redirectUrl.startsWith('http')) {
          const origin = new URL(url).origin;
          redirectUrl = new URL(redirectUrl, origin).href;
        }
        res.resume(); // consume response to free sockets
        return resolve(downloadTarball(redirectUrl, destPath, maxRedirects - 1));
      }

      if (res.statusCode !== 200) {
        res.resume();
        return reject(new Error(`Failed to download tarball: HTTP status ${res.statusCode}`));
      }

      const fileStream = fs.createWriteStream(destPath);
      res.pipe(fileStream);

      fileStream.on('finish', () => {
        fileStream.close(resolve);
      });

      fileStream.on('error', (err) => {
        fs.unlink(destPath, () => {});
        reject(err);
      });
    }).on('error', (err) => {
      fs.unlink(destPath, () => {});
      reject(err);
    });
  });
}

async function bootstrap(appDir, force = false) {
  const venvPython = getVenvPython(appDir);
  const versionFile = path.join(appDir, '.swivel_version');

  const isBootstrapped =
    !force &&
    fs.existsSync(appDir) &&
    fs.existsSync(venvPython) &&
    fs.existsSync(versionFile) &&
    fs.readFileSync(versionFile, 'utf8').trim() === PINNED_TAG;

  if (isBootstrapped) {
    return;
  }

  console.log(`[*] Bootstrapping Swivel release ${PINNED_TAG} into ${appDir}...`);
  fs.mkdirSync(appDir, { recursive: true });

  const tempTarball = path.join(os.tmpdir(), `swivel-${PINNED_TAG}-${Date.now()}.tar.gz`);

  try {
    process.stdout.write(`[*] Downloading ${TARBALL_URL}... `);
    await downloadTarball(TARBALL_URL, tempTarball);
    console.log('done.');

    process.stdout.write(`[*] Extracting into ${appDir}... `);
    const tarRes = spawnSync('tar', ['-xzf', tempTarball, '--strip-components=1', '-C', appDir], {
      windowsHide: true,
    });
    if (tarRes.status !== 0) {
      throw new Error(`tar extraction failed with code ${tarRes.status}: ${tarRes.stderr || ''}`);
    }
    console.log('done.');
  } catch (err) {
    console.error('\nError downloading or extracting release tarball:', err.message);
    process.exit(1);
  } finally {
    if (fs.existsSync(tempTarball)) {
      try { fs.unlinkSync(tempTarball); } catch {}
    }
  }

  const py = findPython();
  const venvDir = path.join(appDir, '.venv');

  if (!fs.existsSync(venvPython)) {
    console.log(`[*] Creating Python virtual environment using ${py.bin}...`);
    const venvRes = spawnSync(py.bin, [...py.baseArgs, '-m', 'venv', venvDir], {
      cwd: appDir,
      stdio: 'inherit',
      windowsHide: true,
    });
    if (venvRes.status !== 0) {
      console.error('\nError creating Python virtual environment');
      process.exit(1);
    }
  }

  const reqFile = path.join(appDir, 'requirements.txt');
  if (fs.existsSync(reqFile)) {
    console.log('[*] Installing dependencies from requirements.txt...');
    const pipRes = spawnSync(venvPython, ['-m', 'pip', 'install', '-r', reqFile], {
      cwd: appDir,
      stdio: 'inherit',
      windowsHide: true,
    });
    if (pipRes.status !== 0) {
      console.error('\nError installing dependencies via pip');
      process.exit(1);
    }
  }

  fs.writeFileSync(versionFile, PINNED_TAG, 'utf8');
  console.log(`[+] Swivel ${PINNED_TAG} bootstrapped successfully.\n`);
}

function ensureBrowser(appDir) {
  const venvPython = getVenvPython(appDir);
  const browserMarker = path.join(appDir, '.browser_installed');

  if (fs.existsSync(browserMarker)) {
    return;
  }

  console.log('[*] Setting up Playwright Chromium browser for live demo (lazy first-run install)...');
  try {
    const res = spawnSync(venvPython, ['-m', 'playwright', 'install', 'chromium'], {
      cwd: appDir,
      stdio: 'inherit',
      windowsHide: true,
    });
    if (res.status === 0) {
      fs.writeFileSync(browserMarker, '1', 'utf8');
      console.log('[+] Chromium browser installed.\n');
    } else {
      console.error('Warning: Failed to install Playwright Chromium browser');
    }
  } catch (err) {
    console.error('Warning: Failed to install Playwright Chromium browser:', err.message);
  }
}

function verifyGeminiKey() {
  if (!process.env.GEMINI_API_KEY || !process.env.GEMINI_API_KEY.trim()) {
    console.error(`
Error: GEMINI_API_KEY environment variable is not set.
Please set the GEMINI_API_KEY environment variable before running this command:
  export GEMINI_API_KEY="your-api-key"    # macOS / Linux
  set GEMINI_API_KEY="your-api-key"       # Windows Command Prompt
  $env:GEMINI_API_KEY="your-api-key"      # Windows PowerShell

Swivel never prompts for or stores API keys.
`);
    process.exit(1);
  }
}

function runPython(appDir, moduleOrScript, args) {
  const venvPython = getVenvPython(appDir);
  const isModule = moduleOrScript.startsWith('-m ');
  const pyArgs = isModule
    ? ['-m', moduleOrScript.slice(3), ...args]
    : [moduleOrScript, ...args];

  const proc = spawn(venvPython, pyArgs, {
    cwd: appDir,
    stdio: 'inherit',
    env: process.env,
    windowsHide: false,
  });

  proc.on('close', (code) => {
    process.exit(code ?? 0);
  });

  proc.on('error', (err) => {
    console.error('Failed to start process:', err.message);
    process.exit(1);
  });
}

async function main() {
  const args = process.argv.slice(2);
  const command = args[0] || 'help';

  if (command === 'version' || command === '--version' || command === '-v') {
    console.log(`swivel-books launcher: v${LAUNCHER_VERSION}`);
    console.log(`pinned release tag  : ${PINNED_TAG}`);
    console.log(`managed install dir : ${MANAGED_DIR}`);
    return;
  }

  if (command === 'help' || command === '--help' || command === '-h') {
    printUsage();
    return;
  }

  if (command === 'update') {
    await bootstrap(MANAGED_DIR, true);
    return;
  }

  // All runtime commands require bootstrap
  await bootstrap(MANAGED_DIR, false);

  const subArgs = args.slice(1);

  switch (command) {
    case 'setup': {
      runPython(MANAGED_DIR, '-m src.first_run', subArgs);
      break;
    }

    case 'assistant': {
      runPython(MANAGED_DIR, '-m src.assistant.server', subArgs);
      break;
    }

    case 'demo': {
      verifyGeminiKey();
      ensureBrowser(MANAGED_DIR);
      runPython(MANAGED_DIR, 'run.py', ['--live', ...subArgs]);
      break;
    }

    case 'intake': {
      verifyGeminiKey();
      runPython(MANAGED_DIR, '-m src.intake.email_intake', subArgs);
      break;
    }

    case 'receipt': {
      verifyGeminiKey();
      runPython(MANAGED_DIR, '-m src.intake.receipt_intake', subArgs);
      break;
    }

    default: {
      console.error(`Unknown command: "${command}"\n`);
      printUsage();
      process.exit(1);
    }
  }
}

main().catch((err) => {
  console.error('Fatal launcher error:', err);
  process.exit(1);
});
