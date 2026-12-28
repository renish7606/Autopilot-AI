# Using AutoPilot

[AutoPilot AI](../README.md)

[Dashboard](#dashboard) · [Folder access](#folder-access) · [Documents](#documents) · [Command line](#command-line) · [Updates and recovery](#updates-and-recovery)

## Dashboard

- Start with **Auto** or choose a planner in the prompt box. **Quick actions** and the four starter buttons fill in an editable prompt. Press **Enter** to send or **Shift+Enter** for a new line.
- Use **Search chats** to filter recent sessions by their latest task. Select a session to continue it. Use **New chat** for a fresh conversation.
- Review the target, arguments and risk before choosing **Allow once** or **Deny**. You can draft another prompt while a decision is pending. Sending and switching sessions wait for that decision.
- Open **Inspector** to check the latest tool output or verification evidence. The sidebar and inspector open as drawers on narrow screens. Use **Escape** to close a drawer.
- **Connected** indicates the browser connection to the local agent. The **Ollama** indicator checks both the service and the configured model. When offline, click **Start** beside Ollama to launch the installed Ollama server on the standard loopback port. This does not install a model or configure startup. **Reconnect** retries the agent connection without resending your task. If a connection drops mid-task, check history before repeating it.
- Use **Index workspace** to update semantic search across approved folders. Expand any indexing issues to see the reported errors.

### Routines and task history

- Run **Create folder Reports** and choose **Allow once**. Open **Routines**, choose **Create a folder**, give it a name and select **Save routine**. Expand it, enter a different folder and choose **Run routine**. Review the new destination before approving.
- A routine saves its name and a supported operation type. Each run uses new inputs and current permissions. Supported operations include file listing, search, reading, local summarization, folder creation, copying, new text or Office files, public search and product comparison. Public searches send the new query to the search service. The comparison routine compares up to five results without exporting a file. Arbitrary commands, desktop actions and approval decisions are excluded. Chat history can still contain the inputs and outputs from each run.
- **Tasks** shows progress and verified results. **Stop** asks the agent to stop at a safe boundary. In-flight work may finish and completed changes remain. **Pause** holds a local operation before approval. **Resume review** shows the preview again. The original five-minute limit still applies. Closing the connection or restarting discards pending approvals. Check Tasks and the destination before retrying an interrupted operation.
- Under **Chats**, **Forget context** clears remembered files, answers and apps for the current chat. **Clear chat** also removes its local history. Neither deletes files, saved routines, backups, keys or model usage counts. **Clear usage** in AI settings removes the separate aggregate counters.

## Folder access

The workspace is the `workspace/` folder in your checkout. To grant access to another folder, run the following commands in PowerShell from your project folder. Adjust the Downloads path if Windows has moved it. Only approve folders you intend AutoPilot to search and read.

~~~powershell
# Approve Downloads for search and reading
.\.venv\Scripts\python.exe -m autopilot_ai.cli --approve-dir "$env:USERPROFILE\Downloads"

# Review saved approved directories
.\.venv\Scripts\python.exe -m autopilot_ai.cli --list-approved-dirs
~~~

To revoke access, choose the command for one folder or the command for all folders.

~~~powershell
# Remove one approved directory, or clear the list
.\.venv\Scripts\python.exe -m autopilot_ai.cli --unapprove-dir "$env:USERPROFILE\Downloads"
.\.venv\Scripts\python.exe -m autopilot_ai.cli --clear-approved-dirs
~~~

You can also pass **--approved-dir "C:\path\to\folder"** for one command without saving that directory to the list. Approved directories grant access only to the features described above. Paths outside the approved roots, traversal paths, and symbolic links are rejected.

Application approvals are managed separately. Only grant a standing launch permission to an app you trust.

~~~powershell
.\.venv\Scripts\python.exe -m autopilot_ai.cli --approve-app notepad
.\.venv\Scripts\python.exe -m autopilot_ai.cli --list-approved-apps
~~~

### Updating the semantic index

Use **Index workspace** after adding, editing or removing documents. Each refresh scans the approved roots and hashes supported files up to 500 KB. It batches changed documents and skips extraction and embedding for unchanged files. The first refresh upgrades old entries. Fully scanned roots lose deleted entries. Unavailable or omitted roots retain their index data, and searches are restricted to currently approved roots.

The index uses the configured embedding model, which defaults to **nomic-embed-text**. Changing **AUTOPILOT_EMBED_MODEL** selects a separate collection after restart. Refresh it before searching. The process caches up to 64 recent query vectors. Search results and permissions are checked on each request.

## App commands and follow-ups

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

## Documents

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

### More example requests

- **List open windows**, then **Can you summarize that open Atomic Habit PDF?** uses the PDF filename in the last verified window list, including a minimized Edge window. AutoPilot looks for a matching file in approved folders and summarizes verified text locally in Auto. It asks you to choose when the path is uncertain. A window title cannot provide the actual page text. For a browser-only PDF, attach a downloaded copy. This workflow reads the matching file on disk, so it cannot see unsaved annotations or the current browser page.
- **Summarize Atomic Habits book** asks the general-question model for a book overview. It identifies the answer as general knowledge. To use a particular edition, supply the PDF instead.
- **What is machine learning?** uses the general-question route in the dashboard. The model has no live data or access to your desktop during a chat answer.
- **Read PDF Interview_Prep at Downloads** looks for Interview_Prep.pdf in an approved Downloads folder. **Summarize Interview_Prep.pdf** and **Summarize it** use a verified read. A preview remains available if the model is unavailable.
- **Open https://example.com and summarize the page** uses the verified public page text. Scores are quoted from matching excerpts where available. A blocked site, an unreadable scorecard or outdated data can prevent a live answer.
- **Open Amazon, search for laptops under ₹60,000, compare the top five and prepare an Excel sheet** uses public search snippets for amazon.in. The comparison covers matching advertised prices, without ranking product quality or confirming checkout prices. If five distinct product links have clear prices, AutoPilot can preview comparison.xlsx through the Excel tool. Otherwise it reports what it could confirm.
- **Minimize window "Chrome"** can resolve a unique partial title for approval. Enable **Focus, minimize, maximize or restore** in the Windows connection first. When several titles match, use **List open windows** and provide the full title.

## Command line

Use PowerShell in the project folder with the [virtual environment activated](development.md#manual-setup). Replace the sample filenames and session IDs with your own.

Use the heuristic planner for a supported task without Ollama.

~~~powershell
python -m autopilot_ai.cli "Show me the files in this folder" --planner heuristic
~~~

For local model planning, start Ollama and check that the configured model is installed.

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
python -m autopilot_ai.cli "Read report.pdf" --planner heuristic
python -m autopilot_ai.cli "Open report.pdf" --planner heuristic

# Read a public web page or search the public web
python -m autopilot_ai.cli "Open https://example.com" --planner heuristic
python -m autopilot_ai.cli "Search the web for Python 3.12 release notes" --planner heuristic

# Inspect the foreground window. The delay lets you switch to another app
python -m autopilot_ai.cli "Inspect active window" --planner heuristic --delay-seconds 5

# Print the full structured report, including verification evidence
python -m autopilot_ai.cli "Find files containing budget" --planner heuristic --debug
~~~

A PDF request may ask for clarification if multiple approved files share the same name. Use its full path to identify the intended file.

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

Resume a conversation by passing its ID in interactive mode.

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
python -m autopilot_ai.cli "Open report.pdf" --planner heuristic --approve
~~~

The dashboard displays the validated arguments and reviewed paths. **Allow once** resumes the stored operation without replanning. **Deny** revokes the request on the server. Each request is single-use, bound to its session and connection, and expires after five minutes. A changed set of roots invalidates the preview. A reviewed copy batch checks source digests and never adds newly discovered files.

**Always allow this app** saves a direct application launch permission after a verified launch. Existing saved permissions remain in effect. Approved shell commands can run with your Windows account privileges. Automatic inspection is restricted to specific commands and arguments. LangGraph cannot invoke general shell commands.

## Updates and recovery

Close the running server before updating. Back up the project’s **data** and **workspace** folders to a private location. Keep any files in other approved folders separately. Update the source in place, preserving these folders, then double-click **Update AutoPilot.cmd**. It refreshes dependencies and rebuilds the dashboard. It does not fetch source updates. Before installing, it backs up an existing history database to **data/backups**. Backups can contain private messages.

If setup stops, fix the reported dependency or disk issue and rerun **Update AutoPilot.cmd**. If a history restore is necessary, stop the server, keep a separate copy of the current data directory, and restore the chosen backup as **data/autopilot_memory.db** in a clean data folder. Restore other settings from the same backup. Restoring an older database also restores its chat history, routines and usage counts. Use **Start AutoPilot.cmd** to reopen the app. It never replays a pending write.

To remove AutoPilot, first disconnect accounts and remove saved keys in Settings and MCP connections. Close the server and keep any needed work and backups outside the installation folder. You can then remove that folder. Python, Node.js and Ollama are separate installations. Files in other approved folders remain on disk.

## Data and privacy

- The local model runs through Ollama on your computer. No paid AI service is required.
- Task history and approval lists are stored under **data/**. Task history can include tool output, including text read from files. Keep this local database private.
- Web search sends the search query to public search providers. Opening a webpage makes requests to that public site.
- Browser automation uses a fresh unsigned session. It does not access cookies or credentials from your normal browser.
- Desktop screenshots are saved under **down/screenshots/** and may contain information visible in the captured window.
- Review the repository .gitignore before committing. Runtime data, virtual environments, model files, browser binaries, and screenshots should not be committed.

## Known limitations

- Filename search scans directories. Semantic content search requires an index refresh after files change.
- PDF text extraction does not include OCR for scanned or image-only pages.
- Headless browser access can fail when sites block automation, require sign-in, or return an error response.
- Public web search depends on internet connectivity and third-party provider availability.
- Desktop inspection reads the foreground window only. Screenshot fallback captures its visible region, not hidden content.
- Desktop mouse and keyboard requests are one explicit action at a time and require approval.
- Command execution has approval and pattern checks but is not isolated by an operating-system sandbox. Only run commands you trust.
- The dashboard can clear a conversation. The CLI can display history but does not offer a clear-history command.
