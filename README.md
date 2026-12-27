<div align="center">

# AutoPilot AI

### A local-first computer-use agent for Windows

Plan a task, use an approved computer tool, and verify the result.

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![FastAPI](https://img.shields.io/badge/FastAPI-local%20API-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Ollama](https://img.shields.io/badge/Ollama-local%20LLM-black?logo=ollama&logoColor=white)](https://ollama.com/)
[![Playwright](https://img.shields.io/badge/Playwright-browser%20automation-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/)
[![Pydantic](https://img.shields.io/badge/Pydantic-validation-E92063?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![pywinauto](https://img.shields.io/badge/Windows%20UIA-pywinauto-0078D4)](https://pywinauto.readthedocs.io/)
[![PyAutoGUI](https://img.shields.io/badge/Desktop%20fallback-PyAutoGUI-555555)](https://pyautogui.readthedocs.io/)
[![SQLite](https://img.shields.io/badge/Task%20history-SQLite-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)

<sub>Maintainer: [Renish](https://github.com/renish7606) | [GitHub repository](https://github.com/renish7606/Autopilot-AI)</sub>

</div>

AutoPilot AI is a local-first Windows agent that performs bounded computer tasks through an allowlisted tool system. A local Ollama model can help interpret requests; deterministic checks enforce tool arguments and permissions. No paid AI API is required.

## Contents

- [How it works](#how-it-works)
- [Current capabilities](#current-capabilities)
- [Requirements](#requirements)
- [Installation](#installation)
- [Run the agent](#run-the-agent)
- [Run the dashboard](#run-the-dashboard)
- [Approvals and directory access](#approvals-and-directory-access)
- [Tests](#tests)
- [Data and privacy](#data-and-privacy)
- [Known limitations](#known-limitations)

## How it works

Each task follows the same safety-oriented flow:

1. Auto mode handles familiar tasks directly. The dashboard uses your question preference for general chat and keeps document summaries local in Auto. The CLI uses local models. More complex workflows can use LangGraph with Ollama.
2. Validate the plan and its arguments against the supported tools and policies.
3. Request approval for operations that launch apps, change files, run higher-risk commands, or control the desktop.
4. Execute the registered tool.
5. Independently check the result and report completion only when verification passes.

The CLI and dashboard default to **Auto**. Direct commands such as “Find PDFs” work with Ollama offline. **Heuristic** forces deterministic parsing. **Ollama** compares a local model proposal against the deterministic plan and falls back if they differ. **LangGraph** lets the model select one tool at a time. A model answer alone cannot mark an action completed.

All modes use the shared step executor in [agent.py](autopilot_ai/agent.py). It derives risk from validated arguments, checks paths, executes registered tools, and verifies each result. Local greetings and help return an answer without claiming a tool ran.

```mermaid
flowchart LR
    A[Task request] --> B[Auto router or selected planner]
    B --> C[Intent and argument validation]
    C --> D{Approval required?}
    D -->|Yes| E[User reviews and approves]
    D -->|No| F[Allowlisted tool]
    E --> F
    F --> G[Independent verification]
    G --> H[Result and evidence]
```

## Current capabilities

| Capability | Current behavior |
| --- | --- |
| File search | Recursively searches filenames under the workspace and approved directories; supports names and extensions such as PDF, DOCX, and images. Use “Find files about travel” for indexed content. |
| Semantic search | Install the local embedding model with **ollama pull nomic-embed-text**. Use **Index workspace** to index supported documents from approved folders. Snippets are checked against the current files. |
| Directory listing | Lists immediate entries in the primary workspace. |
| File reading | Reads supported text and code formats and extracts text from PDFs. Results are size-limited and checked against a fresh disk read. |
| PDF viewing | Opens an approved PDF with the Windows default PDF application. Requires approval and verifies that the active window title identifies the PDF. Say **Read filename.pdf** to extract its text instead. |
| File changes | Creates directories, copies files without overwriting, and creates, appends to, or overwrites text files under approved roots. Requires approval and verifies the result. |
| Browser | Opens public HTTP/HTTPS pages in a fresh, headless Playwright session and returns visible page text. It does not use your regular browser profile or sign-in. |
| Web search | Searches public web providers through the free DDGS package. No API key is required; internet access is. |
| Windows desktop | Reads the foreground window through UI Automation, with a screenshot fallback. One explicitly requested mouse or keyboard action is available with approval. |
| Application launch | Launches supported installed Windows applications. Use **Allow once** or explicitly save permission for direct launches without arguments. Model-selected launches always require review. |
| Command runner | Runs commands from an approved working directory. A small set of inspection commands runs without approval; other commands require approval and are subject to command-pattern checks. |
| Task history | Stores task history locally in SQLite. Resume file selections and numbered results in the dashboard or with CLI --resume. |

Multi-step file workflows are bounded. They verify each step and stop when a required step fails. This is not yet a general-purpose agent that can dynamically use every tool for arbitrary workflows.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer
- Node.js and npm to build the dashboard or run its development server
- Ollama is optional; use the heuristic planner without it
- Free disk space on D: for the virtual environment, dependencies, browser files, and local model

## Installation

The commands below use **D:\Agent** as the project location and put large downloads under **D:\Agent\down**.

~~~powershell
Set-Location D:\Agent

New-Item -ItemType Directory -Force .\down | Out-Null
python -m venv .venv
.\.venv\Scripts\Activate.ps1

$env:PIP_CACHE_DIR = "D:\Agent\down\pip-cache"
$env:PLAYWRIGHT_BROWSERS_PATH = "D:\Agent\down\playwright-browsers"

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m playwright install chromium
~~~

If PowerShell blocks virtual-environment activation, run this in the same window, then activate:

~~~powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.venv\Scripts\Activate.ps1
~~~

Run Python commands from the project root. This prevents pytest from collecting unrelated files elsewhere on the computer.

## Run the agent

Use the deterministic planner to try a supported task without Ollama:

~~~powershell
python -m autopilot_ai.cli "Show me the files in this folder" --planner heuristic
~~~

To use local model planning, make sure Ollama is running and the configured model is installed:

~~~powershell
ollama list
$env:AUTOPILOT_MODEL = "qwen2.5:0.5b"
python -m autopilot_ai.cli "Show me the files in this folder" --planner ollama
~~~

The local model defaults to **qwen2.5:0.5b** and connects to **http://127.0.0.1:11434**. Set AUTOPILOT_MODEL to select another model already installed in Ollama. If Ollama is unavailable or its plan does not match the validated intent, supported requests may use the deterministic fallback.

### Example requests

~~~powershell
# List the workspace
python -m autopilot_ai.cli "Show me the files in this folder" --planner heuristic

# Search filenames and file types
python -m autopilot_ai.cli "Find files containing budget" --planner heuristic
python -m autopilot_ai.cli "Find PDFs" --planner heuristic
python -m autopilot_ai.cli "Show PDFs in ML" --planner heuristic

# Read PDF text, or open a PDF in the Windows viewer
python -m autopilot_ai.cli "Read C:\Users\ASUS\Downloads\Renish_Resume.pdf" --planner heuristic
python -m autopilot_ai.cli "Open C:\Users\ASUS\Downloads\Renish_Resume.pdf" --planner heuristic

# Read a public web page or search the public web
python -m autopilot_ai.cli "Open https://example.com" --planner heuristic
python -m autopilot_ai.cli "Search the web for Python 3.12 release notes" --planner heuristic

# Inspect the foreground window; the delay lets you switch to another app
python -m autopilot_ai.cli "Inspect active window" --planner heuristic --delay-seconds 5

# Print the full structured report, including verification evidence
python -m autopilot_ai.cli "Find files containing budget" --planner heuristic --debug
~~~

A PDF request may ask for clarification if multiple approved files share the same name. Use its full path to identify the intended file.

### Updating the semantic index

Use **Index workspace** after adding, editing or removing documents. Each refresh scans the approved roots and hashes supported files up to 500 KB. It batches changed documents and skips extraction and embedding for unchanged files. The first refresh upgrades old entries. Fully scanned roots lose deleted entries. Unavailable or omitted roots retain their index data, and searches are restricted to currently approved roots.

The index uses the configured embedding model, which defaults to **nomic-embed-text**. Changing **AUTOPILOT_EMBED_MODEL** selects a separate collection after restart. Refresh it before searching. The process caches up to 64 recent query vectors. Search results and permissions are checked on each request.

### Interactive CLI

Start an interactive session with the deterministic planner.

~~~powershell
python -m autopilot_ai.cli --interactive --planner heuristic
~~~

After a search, reply **the second one** to select a path, **Read the second one** to read it, or **Open it** after selecting a PDF to preview a viewer launch. A number in response to an ambiguous read continues the requested read. In interactive mode, type **approve** or **deny** to decide a pending operation. Type **exit** or **quit** to end the session.

A request like **Find text files and read the second one** goes directly through a verified search and read. Use **read the next one**, **read previous**, or **read it again** to continue. Type **show context** to see the current selection and numbers. An unrelated task starts a fresh selection. The dashboard keeps recent turns visible.

**Summarize it** and **What does it say about expenses?** read and verify the selected file again before sending up to 6,000 characters to your local Ollama endpoint. The model receives no tools. Its answer can contain mistakes. If the model is unavailable, AutoPilot shows a verified excerpt. After a failed read, correct the file or folder access and type **retry**. This command only retries a file read.

SQLite stores up to 500 file choices per session, the selected path, pending file choice and failed read path. Every new read checks the current approved directories. **Forget context** clears these choices. The separate local task history still contains past tool inputs and outputs, which may include file contents. Pending approvals and folder clarifications expire when the process ends.

View recent history or a specific session with these commands.

~~~powershell
python -m autopilot_ai.cli --history
python -m autopilot_ai.cli --history SESSION_ID
~~~

To resume a conversation session, provide its ID when starting interactive mode:

~~~powershell
python -m autopilot_ai.cli --interactive --planner heuristic --resume SESSION_ID
~~~

### Approve a planned operation

Use **--interactive** to approve a specific stored operation. A new task discards the preview. The one-shot **--approve** flag authorizes deterministic actions in a fresh run, including a new search for a file batch. It cannot pre-authorize model-selected operations.

~~~powershell
# Preview first
python -m autopilot_ai.cli "Create folder reports" --planner heuristic

# Review the plan, then approve the same request
python -m autopilot_ai.cli "Create folder reports" --planner heuristic --approve

# Opening a PDF also requires approval
python -m autopilot_ai.cli "Open C:\Users\ASUS\Downloads\Renish_Resume.pdf" --planner heuristic --approve
~~~

The dashboard displays the validated arguments and reviewed paths. **Allow once** resumes the stored operation without replanning. **Deny** revokes the request on the server. Each request is single-use, bound to its session and connection, and expires after five minutes. A changed set of roots invalidates the preview. A reviewed copy batch checks source digests and never adds newly discovered files.

**Always allow this app** saves a direct application launch permission after a verified launch. Existing saved permissions remain in effect. Approved shell commands can run with your Windows account privileges. Automatic inspection is restricted to specific commands and arguments. LangGraph cannot invoke general shell commands.

## Run the dashboard

### Production-style local dashboard

Build the frontend, then start the local server:

~~~powershell
.\build.ps1
python -m autopilot_ai.web
~~~

Open **http://127.0.0.1:8000**. Restart the local server after Python changes and refresh the page after rebuilding the dashboard.

### Using the dashboard

- Start with **Auto** or choose a planner in the prompt box. **Quick actions** and the four starter buttons fill in an editable prompt. Press **Enter** to send or **Shift+Enter** for a new line.
- Use **Search sessions** to filter recent sessions by their latest task. Select a session to continue it. Use **New session** for a fresh conversation.
- Review the target, arguments and risk before choosing **Allow once** or **Deny**. You can draft another prompt while a decision is pending. Sending and switching sessions wait for that decision.
- Open **Inspector** to check the latest tool output or verification evidence. The sidebar and inspector open as drawers on narrow screens. Use **Escape** to close a drawer.
- **Connected** indicates the browser connection to the local agent. The **Ollama** indicator checks both the service and the configured model. When offline, click **Start** beside Ollama to launch the installed Ollama server on the standard loopback port. This does not install a model or configure startup. **Reconnect** retries the agent connection without resending your task. If a connection drops mid-task, check history before repeating it.
- Use **Index workspace** to update semantic search across approved folders. Expand any indexing issues to see the reported errors.

### AI providers in Settings

The dashboard defaults to **Auto**. Try **Explain LangGraph in detail**, then **Give me an example**. The composer shows the expected model for general questions. Generated chat answers show which provider and model responded. No API key is required for Ollama or direct Windows tools. After updating an existing checkout, install the current requirements in the project virtual environment, rebuild the dashboard and restart the backend.

For **Gold price today**, specify the market or reply **in rupees** or **in USD** in the same session. AutoPilot searches the public web for a dated quote using the metal, date, market and unit. The Indian gold search defaults to 24K per gram. The USD search uses troy ounces. The answer identifies matching search excerpts or says when a quote cannot be verified. Check the linked source for current rates. Ordinary model answers have no live market feed.

1. Open **Settings → AI models** and expand **Gemini** or **OpenAI**. Create an API key in [Google AI Studio](https://aistudio.google.com/apikey) or the [OpenAI developer platform](https://platform.openai.com/api-keys). Paste it only in the matching password field.
2. Choose **Test connection**. The backend contacts the provider's model listing endpoint. No chat or document is sent during testing. A successful listing does not guarantee generation access, available credits or support for all output formats.
3. Select a text model and choose **Save model**. AutoPilot verifies the list again before updating Windows Credential Manager. For a saved connection, leave the key field empty to test it or switch models. To rotate the key, enter its replacement and repeat the test and save steps.
4. Select a default for answers or choose the provider in the composer for the current chat. Try **Explain supervised learning**. Review the model, message and instructions. **Share once** authorizes this specific request. **Deny** cancels without contacting the inference endpoint. A review expires after five minutes.
5. To disconnect, choose **Remove key → Confirm removal**. This deletes the local credential. Revoke the original key in the provider console if needed.

Cloud answers use the official Python SDKs, OpenAI Responses or Gemini generateContent. They can include the selected page, a document excerpt, previous answer or web text when relevant. Review the full text before sharing. Normal conversation history and the last answer can be saved in local SQLite. The browser stores the default provider name. The key is submitted to the local backend for testing and saving and is never returned by the settings API. Saved credentials are per Windows user and checkout. Other programs running as that Windows user may have access to the vault.

Embeddings, Gmail and Drive processing and the CLI keep their existing local model paths. Other tools such as web search and connected services still use their own networks and permissions. Selecting a cloud answer provider grants no desktop permission. Word exports and other changes still require their normal reviews. Cloud usage may be billed under the provider's account and data policies.

### Phase 8.5–8.8 provider controls

Open **Settings → AI models**. These controls persist in the local database across dashboard sessions.

- **8.5 · Auto routing** lets you set separate preferences for general questions and app planning. Both default to Gemini first. If its key is missing, Auto checks OpenAI, then uses local processing. Choose OpenAI first to reverse that order, or choose Ollama for questions and local shortcuts for app planning.
- **8.6 · AI privacy** defaults to **Review every request**. Auto keeps document and tool context local. Select a cloud model explicitly to review and share an excerpt. **Keep context local** also keeps previous answers local even with a cloud model selected. New questions and app commands still require review before sharing. **Local AI only** blocks dashboard cloud generation, cloud planning and key tests. Web searches and connected tools have separate permissions.
- **8.7 · If unavailable** defaults to **Ask before switching**. After a temporary outage, timeout or rate limit, Auto can offer one other connected cloud model, or Ollama for questions. Each switch requires a new approval. Choose **Stop** to disable offers. Denials, rejected keys and manually selected models never trigger a backup request.
- **8.8 · Model usage** shows dashboard generation and planning attempts by model for today or the last 7 or 30 UTC days. It includes failures, average request time and available token counts. A backup counts as a separate attempt. Key tests, direct tools and approval wait time are excluded. Tracking starts enabled. Turn off **Track usage locally** to pause it or use **Clear usage** to remove the counters. They contain no prompts, replies or API keys. Chat history is separate. Check the provider's billing page for charges.

### Phase 8.9 provider reliability

The hint under the composer estimates the route for common requests as you type. Drafts stay in your browser until you submit. The actual cloud review names the model and shows the outgoing text. For question follow-ups such as **Give me an example**, this can include the original question and the previous answer. Use **Keep context local** to handle those follow-ups with Ollama. **Forget context** clears the topic without deleting saved history.

| Situation | What to do |
| --- | --- |
| A manually selected provider is disconnected | Choose **Open AI settings** to reconnect it, or choose **Auto** yourself. Changing the composer affects this chat. Change **Default for answers** for new chats. |
| A key is rejected | Check or replace it in **Settings → AI models**. No backup request is made. |
| A request times out or hits a rate limit | Check the service and quota. Auto can offer one backup for review. The first attempt may still count toward usage. |
| Ollama is offline or a model is missing | Start Ollama from the dashboard and check the model status in Settings. Send the request again when ready. |
| Privacy settings changed during review | Reopen Settings, verify the current policy and submit again. A stale review cannot authorize a new request. |

### App planning and follow-ups

Use **Auto**, **Gemini** or **OpenAI** in the dashboard. Direct commands such as **Open Notepad** still use the local planner. For natural app tasks the dashboard previews the request, app name and allowed operations before sending anything to the chosen model. **Share once** permits planning only. Review the exact local action separately with **Allow once**. A model cannot select a process ID, execute a shell command, grant itself approval or change the target app.

Try these commands in the same chat.

| Command | Expected behavior |
| --- | --- |
| Open Notepad | Launches the app and remembers it after verification. |
| Make tables of 1 to 10 in that open Notepad, and do not save | Calculates 100 products locally and previews the text for a blank tab. |
| Open Notepad and draft a short thank-you note | Reviews the launch and the draft separately. Uses one cloud request. |
| Which app did we open? | Shows the last verified launch in this chat. |
| Minimize it | Targets the remembered process using Windows MCP. Requires the window state permission. |
| Show context | Shows the remembered app and file choices. |
| Forget context | Clears the remembered app, answer and file choices. Saved history remains. |

The planner supports launching and adjusting windows for Notepad, Calculator, Chrome, Edge, Paint and Explorer. Focus, minimize, maximize and restore use Windows MCP and its existing permissions. Text insertion is a native Notepad operation. It checks the process, window, editor and blank state again after approval and reads back the result. It does not save, close, type into the foreground window or change the clipboard. If Windows cannot identify a unique editor, open a single blank tab and try again. After replacing a remembered window use **Forget context** and name the app again.

The session stores the app name and local process reference in SQLite. Cloud planning does not attach window titles, screenshots, open documents or desktop contents. Task history can include drafts and the approved target. **Local · Ollama** keeps deterministic shortcuts available, including numeric multiplication tables and quoted text such as **Write "Hello" in Notepad**. Custom AI drafts require a configured cloud model. Use the interactive CLI for local action reviews.

### Questions and documents in Auto mode

#### Phase 7 conversations

Enter one request per turn. Auto recognizes common English and Hinglish phrases, including some spelling mistakes. These examples use approved folders and work without a model for the search itself.

| Request | Result |
|---|---|
| Show me my downloaded PDFs | Search the approved Downloads folder |
| Bro, check my downloads for PDF files | Search the same folder |
| Downloads me kitni PDF hai? | Count matching files after a complete scan |
| Find my latest interview preparation PDF in Downloads | Select the most recently modified matching file, asking you to choose if timestamps tie |
| Minimize Chrome | Select a matching window and preview the action if permission is enabled |

Try this sequence in one chat with a readable document and Ollama running.

~~~text
Find my latest interview preparation PDF in Downloads
Summarize it
Explain the machine learning section
Prepare 20 interview questions from it
Save those questions in Word
~~~

You can also ask **Find the latest resume in Downloads, improve its content and save it as Revised.docx**. Auto searches filenames, reads the selected document, asks the local model to rewrite its text and shows the proposed Word contents. Check the draft before approving. The Office connection needs Word write permission and Office read permission for a DOCX source. A new file is created in the workspace only after approval. The original stays unchanged. Use the dashboard or interactive CLI to approve the exact draft.

Document answers use up to 6,000 characters of extracted text or the active PDF page. A long document may be only partly covered. Ask for 1 to 30 interview questions at a time. Auto checks the count and removes exact duplicates. It reports a partial result if the model falls short. Check the questions for accuracy and similar wording. The generated Word file contains text and does not preserve the source layout. These workflows support specific combinations of steps.

**Make it shorter** and **Give me an example** use the last local answer. **Save it in Word** proposes Answer.docx. Use **Save it as Questions.docx** to choose a new name. The latest local answer (up to 12,000 characters) can persist in the session's local SQLite context. **Forget context** clears the selection and remembered answer. Existing task history remains. Cloud results are excluded from this memory.

If an exact local filename is missing, AutoPilot can suggest similar names in the requested folder or approved roots. Choose a match before the read proceeds. **Review connection permissions** opens the relevant MCP profile without changing its settings. **Start Ollama** starts the local service on request. Neither action resends the original task.

For recognized cricket scores on Cricbuzz and ESPNcricinfo, Auto can retry an unavailable score using public search with the teams and match format. The fallback query omits the original page URL. Always check match dates.

#### More examples

- **List open windows**, then **Can you summarize that open Atomic Habit PDF?** uses the PDF filename in the last verified window list, including a minimized Edge window. AutoPilot looks for a matching file in approved folders and summarizes verified text locally in Auto. It asks you to choose when the path is uncertain. A window title cannot provide the actual page text. For a browser-only PDF, attach a downloaded copy. This workflow reads the matching file on disk, so it cannot see unsaved annotations or the current browser page.
- **Summarize Atomic Habits book** asks the general-question model for a book overview. It identifies the answer as general knowledge. To use a particular edition, supply the PDF instead.
- **What is machine learning?** uses the general-question route in the dashboard. The model has no live data or access to your desktop during a chat answer.
- **Read PDF Interview_Prep at Downloads** looks for Interview_Prep.pdf in an approved Downloads folder. **Summarize Interview_Prep.pdf** and **Summarize it** use a verified read. A preview remains available if the model is unavailable.
- **Open https://example.com and summarize the page** uses the verified public page text. Scores are quoted from matching excerpts where available. A blocked site, an unreadable scorecard or outdated data can prevent a live answer.
- **Open Amazon, search for laptops under ₹60,000, compare the top five and prepare an Excel sheet** uses public search snippets for amazon.in. The comparison covers matching advertised prices, without ranking product quality or confirming checkout prices. If five distinct product links have clear prices, AutoPilot can preview comparison.xlsx through the Excel tool. Otherwise it reports what it could confirm.
- **Minimize window "Chrome"** can resolve a unique partial title for approval. Enable **Focus, minimize, maximize or restore** in the Windows connection first. When several titles match, use **List open windows** and provide the full title.

### MCP connections

AutoPilot hosts seven bundled local MCP servers using the official Python SDK over stdio. All start disabled. The same saved permissions apply to the dashboard and CLI. Run the normal Python dependency install and frontend build after updating. Git needs a trusted Git installation on PATH. Playwright needs the Chromium installation described above.

1. Open **MCP connections** in the sidebar and select **Local Git**, **Playwright**, **Windows**, **Microsoft Office**, **GitHub**, **Gmail** or **Google Drive**. See [cloud setup](#optional-cloud-connections) for account access.
2. For Git, enter the absolute path to a trusted repository under a currently approved folder. Leave it blank only when the workspace itself contains a .git directory. AutoPilot never searches parent folders for a repository. Linked worktrees, external configuration and repository-defined filters are unsupported.
3. Select tools and choose **Enable connection**. Only read tools are preselected. **Test connection** starts the server, checks the tool catalog and pings the session. The Git test also checks the repository location.
4. Try a prompt from the table. Direct requests work without Ollama. Use **Save permissions** to change the allowed tools or **Disable** to stop that connection. **Connection activity** shows the last 20 events in this process.

| Prompt | Behavior |
|---|---|
| Show git status | Branch and working tree changes |
| Show last 5 commits | Recent subjects, dates and short IDs. Choose 1 to 30 commits. |
| Show git diff | Staged and unstaged changes, limited to 12 KB each |
| Inspect page https://example.com | Title, headings and up to 4,000 characters of visible text |
| List links on https://example.com | Up to 25 HTTP or HTTPS links |
| Click link "About" on https://www.python.org/ | Requests approval to follow a unique same-host link in the same tab |
| Fill "Search" with "docs" on https://www.python.org/ | Requests approval to preview a labeled text field and verify its value. The tab closes without submitting. |
| List open windows | Show up to 60 visible top-level windows |
| Inspect window "Calculator" | Show up to 60 control labels, excluding edit, document and password controls |
| Minimize window "Calculator" | Request approval to minimize the window. Also supports Focus, Maximize and Restore. |
| Check "Wrap text" in window "Editor" | Set an enabled standard Win32 checkbox. Use Uncheck to clear it. |
| Read report.docx | Extract up to 12,000 characters from a Word, Excel or PowerPoint file |
| Create report.docx with # Weekly review | Create a Word heading. Use additional lines for paragraphs. |
| Append Follow up on Friday to report.docx as revised.docx | Add text to a copy |
| Create budget.xlsx with Item,Cost; Hosting,99 | Create a workbook. Separate cells with commas and rows with semicolons or newlines. |
| Set cell B2 in budget.xlsx to 45 as updated.xlsx | Change one cell on the active sheet in a copy |
| Create plan.pptx with Plan \| Goals; Next \| Testing | Create two slides. Separate each title and body with a vertical bar. |

**Windows** needs an interactive Windows session. Use the exact title shown by the list command. Titles must be unique. AutoPilot checks the title, process ID and window handle again after approval. Windows can restrict focus changes. Custom controls and elevated apps may be inaccessible.

**Microsoft Office** works locally on saved files, even without desktop Office. Read and Open extract text from approved folders. Use quotes around paths with spaces. Every write requires approval and a new filename in the primary workspace. Append also works for spreadsheet rows and slides. Edits use a saved source in the workspace and stop if its contents change after preview. Check complex formatting and charts in the copy, as the file libraries may omit unsupported features. Excel inputs are literal values and formulas are never calculated. Files are limited to 10 MB and must use standard .docx, .xlsx or .pptx format. Encrypted files, macros and embedded objects are unsupported.

Link and field labels depend on the target page. Each call uses a new script-free browser context. Sites requiring JavaScript, credentials, pop-ups or form submission may not work. Use non-sensitive sample text. The normal SQLite task history may include your inputs, diffs, page text, window titles, control labels and document contents. The connection activity log omits arguments and results.

**Ready** means enabled and waiting. A task or test starts the selected server, which stays **Connected** until disabled, reconfigured, or idle for 120 seconds. After an error check the target and connection permissions and test again. AutoPilot never automatically replays a click or field preview. Configuration lives under **data/mcp/**. The dashboard accepts the bundled profiles only. It cannot install packages, run arbitrary server commands, or attach remote servers.

### Optional cloud connections

GitHub, Gmail and Google Drive use separate, read-only connections. Each runs locally and sends explicit requests to the selected provider. Enabling a connection does not sync data in the background. **Test connection** checks the API as well as local MCP discovery. A successful test does not guarantee access to every private item.

**GitHub** works with public repositories without signing in. For private repositories, [create a fine-grained token](https://github.com/settings/personal-access-tokens/new) restricted to the repositories you need. Select read access for Issues and Pull requests as needed. Paste the token into **GitHub → Save token** in the dashboard. Keep credentials out of chat.

**Gmail and Google Drive** each require a Google sign-in.

1. In the [Google Cloud API library](https://console.cloud.google.com/apis/library), enable Gmail API or Google Drive API for your project.
2. Configure the Google Auth Platform audience and consent screen. Add your account as a test user if the app is in testing.
3. Under [Clients](https://console.cloud.google.com/auth/clients), create an OAuth client of type **Desktop app**. Download the client JSON and store it outside AutoPilot's workspace and approved folders.
4. In **MCP connections**, select Gmail or Google Drive, choose that JSON file and click **Sign in with Google**. Finish consent in the browser within two minutes. Gmail requests [gmail.readonly](https://developers.google.com/workspace/gmail/api/auth/scopes) and Drive requests [drive.readonly](https://developers.google.com/workspace/drive/api/guides/api-specific-auth). These grants cover the account's readable mail or files. The dashboard tool checkboxes further restrict what AutoPilot can request.
5. Select the tools to allow, click **Enable connection** and then **Test connection**. Repeat for the other service if desired.

| Example request | Result |
|---|---|
| Show GitHub repo octocat/Hello-World | Description, default branch and star count |
| List GitHub issues for octocat/Hello-World | Up to ten open issues from the first twenty issue and pull request entries |
| List GitHub PRs for octocat/Hello-World | Up to ten open pull requests |
| Read GitHub octocat/Hello-World#1 | Title, state and body for the specified number |
| Search Gmail for is:unread | Up to five matching subjects, senders and message IDs |
| Read Gmail message 18af123 | Message text without downloading attachments |
| Summarize Gmail message 18af123 | A local summary of the message |
| Draft a reply to Gmail message 18af123 | Proposed reply text in chat. AutoPilot never sends mail or creates a draft in Gmail. |
| Search Google Drive for Budget | Up to ten file names and IDs |
| Read Drive file 1abcXYZ | Read a Google Doc, Slides text, the first sheet of a spreadsheet, plain text, Markdown, CSV or JSON |
| Summarize Drive file 1abcXYZ | A local summary of the extracted text |

Replace the example IDs with IDs from search results. Reads work without Ollama. Summaries and drafts need your local Ollama model and use up to 6,000 characters. Review generated text before using it. Cloud results are limited to 12,000 characters and provider responses to 2 MB each. Cloud task history records the service, tool and status without the query or returned content. Live chat and the inspector display results.

Windows Credential Manager stores the saved account credentials per user and project. **Disable** stops a connection and retains credentials. **Disconnect account** also deletes the saved credentials on this PC. To revoke provider access, remove the [GitHub token](https://github.com/settings/personal-access-tokens) or [Google app grant](https://myaccount.google.com/connections) at the provider.

### Frontend development mode

Run the backend and Vite frontend in separate PowerShell windows:

~~~powershell
# Terminal 1: backend
Set-Location D:\Agent
.\.venv\Scripts\Activate.ps1
python -m autopilot_ai.web
~~~

~~~powershell
# Terminal 2: frontend
Set-Location D:\Agent\frontend
npm.cmd ci --cache D:\Agent\down\npm-cache
npm.cmd run dev
~~~

Open **http://localhost:5173**. The frontend proxies API and WebSocket requests to the local backend on port 8000.

## Approvals and directory access

The primary workspace defaults to the project’s **workspace** directory. Recursive search and file reading can also use directories you explicitly approve.

~~~powershell
# Approve Downloads for search and reading
python -m autopilot_ai.cli --approve-dir "C:\Users\ASUS\Downloads"

# Review saved approved directories
python -m autopilot_ai.cli --list-approved-dirs

# Remove one approved directory, or clear the list
python -m autopilot_ai.cli --unapprove-dir "C:\Users\ASUS\Downloads"
python -m autopilot_ai.cli --clear-approved-dirs
~~~

You can also pass **--approved-dir "C:\path\to\folder"** for one command without saving that directory to the list. Approved directories grant access only to the features described above; paths outside the approved roots, traversal paths, and symbolic links are rejected.

Application approvals are managed separately:

~~~powershell
python -m autopilot_ai.cli --approve-app notepad
python -m autopilot_ai.cli --list-approved-apps
~~~

## Tests

### Repeatable Windows release check

After installing the project and frontend dependencies, install the Playwright browser and start Ollama with the chat and embedding models available. Run from the project root using the virtual environment.

~~~powershell
.\.venv\Scripts\python.exe -B scripts/check_release.py --check-models
.\.venv\Scripts\python.exe -B scripts/check_release.py
~~~

The second command includes the readiness check, builds the dashboard and runs the suite with simulated Gemini and OpenAI traffic, a disposable Windows credential, local Ollama, MCP, Chromium and an isolated test desktop. It excludes the two tests that inspect or capture your active window. It reports failures and skipped tests, lists changed and untracked files after the build or tests, and returns a nonzero exit code if a required check fails. No models are downloaded automatically.

### Individual checks

Run the test suite from **D:\Agent**:

~~~powershell
Set-Location D:\Agent
.\.venv\Scripts\Activate.ps1
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest -ra
~~~

The default suite includes unit tests, isolated filesystem tests, mocked LangGraph calls and WebSocket approval tests. Build the dashboard first to include the end-to-end approval test when browser tests are enabled. Optional integration tests use environment flags:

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

# Live Windows desktop tests; run from an unlocked interactive desktop
$env:AUTOPILOT_RUN_WINDOWS_INTEGRATION = "1"
python -m pytest tests/test_integration.py -m windows_integration -v -rs
~~~

Integration tests are opt-in. They may need a local Chromium install, a running Ollama model, or an unlocked Windows desktop. Some filesystem tests skip when Windows symlink privileges are unavailable.

For a longer PowerShell walkthrough with sample files and verification commands, see **run.txt**.

## Data and privacy

- The local model runs through Ollama on your computer. No paid AI service is required.
- Task history and approval lists are stored under **data/**. Task history can include tool output, including text read from files; keep this local database private.
- Web search sends the search query to public search providers. Opening a webpage makes requests to that public site.
- Browser automation uses a fresh unsigned session. It does not access cookies or credentials from your normal browser.
- Desktop screenshots are saved under **down/screenshots/** and may contain information visible in the captured window.
- Review the repository .gitignore before committing; runtime data, virtual environments, model files, browser binaries, and screenshots should not be committed.

## Known limitations

- Filename search scans directories. Semantic content search requires an index refresh after files change.
- PDF text extraction does not include OCR for scanned or image-only pages.
- Headless browser access can fail when sites block automation, require sign-in, or return an error response.
- Public web search depends on internet connectivity and third-party provider availability.
- Desktop inspection reads the foreground window only. Screenshot fallback captures its visible region, not hidden content.
- Desktop mouse and keyboard requests are one explicit action at a time and require approval.
- Command execution has approval and pattern checks but is not isolated by an operating-system sandbox; only run commands you trust.
- Calendar integration and arbitrary file deletion are not implemented. The approval-gated command runner has pattern checks, but is not isolated by an operating-system sandbox; do not treat it as unrestricted system control.
- Task history has a view command, but no dedicated CLI command to clear it yet.
