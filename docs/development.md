# Development and testing

[AutoPilot AI](../README.md)

[Manual setup](#manual-setup) Â· [Development servers](#development-servers) Â· [Release checks](#release-checks) Â· [Individual checks](#individual-checks)

## Manual setup

Run these commands in PowerShell from the repository root. Python runs the agent and FastAPI server. Node.js and npm build the React dashboard.

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
$env:PIP_CACHE_DIR = "$PWD\down\pip-cache"
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\down\playwright-browsers"
python -m pip install -e ".[test]"
npm.cmd --prefix frontend ci --cache "$PWD\down\npm-cache"
npm.cmd --prefix frontend run build
~~~

Install Chromium if you need browser automation or browser tests.

~~~powershell
python -m playwright install chromium
~~~

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python` after creating the environment.

### Run the built dashboard

~~~powershell
python -m autopilot_ai.web
~~~

Open [the dashboard](http://127.0.0.1:8000/). Restart the server after changing Python code. Rebuild and refresh the page after frontend changes.

## Development servers

For live frontend updates, start these in separate PowerShell windows from the repository root.

~~~powershell
# Terminal 1
.\.venv\Scripts\python.exe -m autopilot_ai.web
~~~

~~~powershell
# Terminal 2
npm.cmd --prefix frontend run dev
~~~

Open [the Vite development server](http://localhost:5173/). It proxies API and WebSocket requests to port 8000.

## Release checks

After installing the project and frontend dependencies, install the Playwright browser and start Ollama with the chat and embedding models available. Run from the project root using the virtual environment.

~~~powershell
.\.venv\Scripts\python.exe -B scripts/check_release.py --check-models
.\.venv\Scripts\python.exe -B scripts/check_release.py
~~~

The second command includes the readiness check, builds the dashboard and runs the suite with simulated Gemini and OpenAI traffic, a disposable Windows credential, local Ollama, MCP, Chromium and an isolated test desktop. It excludes the two tests that inspect or capture your active window. It reports failures and skipped tests, lists changed and untracked files after the build or tests, and returns a nonzero exit code if a required check fails. No models are downloaded automatically.

### Dashboard benchmark

Run the benchmark after building the dashboard and installing Chromium. It uses a temporary loopback server, a disposable workspace and simulated model status. Compare repeated runs on the same PC.

~~~powershell
.\.venv\Scripts\python.exe -B scripts/benchmark_dashboard.py
~~~

The report separates browser startup, dashboard connection, planning, the first completed file listing, API request count and cold versus reused Office MCP connections.

## Individual checks

Run pytest from the repository root with the virtual environment activated.

~~~powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest -ra
~~~

The default suite includes unit tests, isolated filesystem tests, mocked LangGraph calls and WebSocket approval tests. Build the dashboard first to include the end-to-end approval test when browser tests are enabled. The following commands opt into specific integration tests. Run only the groups you need. The final group inspects the active desktop and can save a screenshot.

~~~powershell
# Exercise both cloud SDKs with simulated HTTPS responses and a disposable Windows credential
$env:AUTOPILOT_TEST_VAULT = "1"
python -m pytest tests/test_ai.py tests/test_provider_state.py -v

# Run the bundled MCP servers against temporary fixtures
$env:AUTOPILOT_RUN_MCP_INTEGRATION = "1"
$env:AUTOPILOT_RUN_BROWSER_INTEGRATION = "1"
python -m pytest tests/test_mcp.py tests/test_office_windows.py tests/test_cloud.py tests/test_dashboard.py -v

# Win32 integration on a separate hidden test desktop
$env:AUTOPILOT_RUN_PRIVATE_DESKTOP = "1"
python -m pytest tests/test_windows_desktop.py -v

# Real Playwright test using local Chromium
$env:AUTOPILOT_RUN_BROWSER_INTEGRATION = "1"
python -m pytest tests/test_integration.py -v

# Local Ollama integration requires the configured chat and embedding models
$env:AUTOPILOT_RUN_OLLAMA_INTEGRATION = "1"
python -m pytest tests/test_integration.py::test_live_ollama_plan_is_used_only_when_it_matches_intent -v

# Live Windows desktop tests. Run from an unlocked interactive desktop
$env:AUTOPILOT_RUN_WINDOWS_INTEGRATION = "1"
python -m pytest tests/test_integration.py -m windows_integration -v -rs
~~~

Integration tests are opt-in. They may need a local Chromium install, a running Ollama model, or an unlocked Windows desktop. Some filesystem tests skip when Windows symlink privileges are unavailable.

For a longer PowerShell walkthrough with sample files and verification commands, see [the PowerShell walkthrough](powershell-walkthrough.txt).
