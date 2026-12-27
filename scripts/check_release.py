"""Run the Windows release checks without paid inference or foreground desktop capture."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import httpx


ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = ("test_real_windows_uia_reads_foreground_window",
            "test_real_windows_active_window_screenshot_is_saved_and_verified")


def check_models(env):
    """Check the same chat and embedding models the live tests will use."""
    host = env.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    if "://" not in host:
        host = "http://" + host
    models = (env.get("AUTOPILOT_MODEL", "qwen2.5:0.5b"),
              env.get("AUTOPILOT_EMBED_MODEL", "nomic-embed-text"))
    if (not re.fullmatch(r"https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?", host, re.I)
            or any(re.search(r"(?:-|:)cloud\b", model, re.I) for model in models)):
        raise SystemExit("Release checks require local models and a loopback OLLAMA_HOST.")
    try:
        response = httpx.get(host + "/api/tags", timeout=4, trust_env=False, follow_redirects=False)
        response.raise_for_status()
        installed = {item["name"] for item in response.json()["models"]}
    except (httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError):
        raise SystemExit("Cannot verify Ollama. Start Ollama and check OLLAMA_HOST before retrying.") from None
    missing = [name for name in models if name not in installed and name + ":latest" not in installed]
    if missing:
        raise SystemExit("Missing local Ollama models. Install or configure " + ", ".join(missing))
    env["OLLAMA_HOST"] = host
    print("Local models ready:", *models, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-models", action="store_true", help="Check local model readiness only")
    args = parser.parse_args()
    env = os.environ.copy()
    check_models(env)
    if args.check_models:
        return 0
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise SystemExit("Install npm and the dashboard dependencies before running the release check.")
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["AUTOPILOT_TEST_VAULT"] = "1"
    for name in ("BROWSER_INTEGRATION", "MCP_INTEGRATION", "PRIVATE_DESKTOP",
                 "WINDOWS_INTEGRATION", "OLLAMA_INTEGRATION"):
        env["AUTOPILOT_RUN_" + name] = "1"
    try:
        subprocess.run([npm, "--prefix", "frontend", "run", "build"], cwd=ROOT, env=env, check=True)
        print("Excluding personal desktop checks:", *EXCLUDED, flush=True)
        subprocess.run([sys.executable, "-B", "-m", "pytest", "-ra", "--tb=short", "-k",
                        " and ".join("not " + name for name in EXCLUDED)], cwd=ROOT, env=env, check=True)
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    finally:
        print("Changed and untracked files for review", flush=True)
        subprocess.run(["git", "status", "--short", "--untracked-files=all"], cwd=ROOT, check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
