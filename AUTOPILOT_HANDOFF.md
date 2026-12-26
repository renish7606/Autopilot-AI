# AutoPilot AI | Codex handoff and roadmap

**Resume at Phase 8.9.** AutoPilot is a Windows assistant that answers questions, works with documents and performs approved actions on the PC. The goal is simple everyday use. A person should be able to describe a task naturally, see what will happen, approve sensitive actions and get a result they can verify.

**Roadmap status.** The local project documents work through 8.8. The original checklist for 8.9–11 was unavailable. The sections below propose the remaining work based on the current implementation, user feedback and known limitations. They are open tasks, not a record of features already delivered.

## Start here on the new Codex account

1. **Open the existing folder `D:\Agent` or clone [renish7606/Autopilot-AI](https://github.com/renish7606/Autopilot-AI) from `main`.** Phase 8 follows the Phase 7 documentation commit `d328cba`. Use the revision containing this handoff or a newer one.
2. **Preserve the working tree.** Check for local changes before updating the checkout. A clone contains committed source and tests. Transfer any newer local edits separately. Avoid resetting or cleaning the checkout.
3. **Check the baseline.** Read the README, inspect the working tree and confirm the Phase 8 files below exist. If they are missing, recover the newer checkout before building on it. The dashboard normally runs at [127.0.0.1:8000](http://127.0.0.1:8000/).
4. **Keep private data on the original PC.** Leave out API keys, OAuth files, local databases, screenshots, personal workspace files, model downloads and virtual environments. On a different Windows profile or checkout, verify connections in **Settings → AI models** and **MCP connections**. Reconnect through the UI if needed.

### Prompt to paste into the new Codex chat

> Read AUTOPILOT_HANDOFF.md and README.md. Check that the existing Phase 8 work is present, including untracked files, and preserve it. Start with **Phase 8.9 only**. Reproduce the listed cases, fix confirmed problems, run the relevant tests and report what passed, what was simulated and anything still blocked. Keep the existing approval and privacy rules. Use synthetic data and simulated cloud responses unless I request a live test. Stop before Phase 9. Do not commit or push unless I ask.

## What already works

| Area | Current baseline |
| --- | --- |
| Conversation | English and some Hinglish requests, file selection, follow-ups, session history, clarification and recovery suggestions. |
| Models | Gemini and OpenAI with keys in Windows Credential Manager. Ollama handles local answers. Auto has separate preferences for questions and app planning. |
| Privacy and reliability | Review before cloud sharing, keep added context local, or use local AI only. Auto can offer one reviewed backup after a temporary failure. Local usage counters track attempts, failures, time and available token counts. |
| Windows | Direct app launches, remembered app references and selected window actions. Notepad can insert verified text or multiplication tables into a blank editor and leave it unsaved. Some combined commands work, but arbitrary action sequences are incomplete. |
| Files and web | Approved folders, PDF reading and split preview, indexed search, Word drafts, public web search and selected price, sports and shopping workflows. |
| MCP | Seven bundled connections covering Git, Playwright, Windows, Microsoft Office, GitHub, Gmail and Google Drive. Each has separate permissions. GitHub, Gmail and Drive are read-only. |

**Provider setup.** Auto defaults to Gemini first for questions and app planning, with review and local usage tracking enabled. Verify the available providers and local model on the current machine. Credentials and saved settings are machine-specific.

**Last test baseline.** The production dashboard built successfully and 398 tests passed in one run with Ollama ready. Two Windows symlink tests were skipped for insufficient permissions. Two live foreground-window and screenshot tests were excluded. Gemini and OpenAI responses were simulated in this run.

## Phase 8.9 — Finish provider reliability and handoff

**Goal.** Make it clear which model will answer, what data it receives and what to do if it cannot respond.

- [ ] **8.9.1 Check routing across real conversation patterns.** Test a new question, a follow-up, a PDF question, an app command and a live-data request in the same session. Compare the composer hint, approval preview and actual result. Fix misleading labels or lost context. Update any README examples that still imply Auto always answers locally.
- [ ] **8.9.2 Check failure recovery.** Simulate missing keys, invalid credentials, timeouts, rate limits, an offline local model and a failed backup. Show a specific recovery action. A denial, explicit provider choice or invalid key must never trigger a second provider. A temporary failure in Auto may offer one backup with fresh approval.
- [ ] **8.9.3 Verify privacy and usage.** Change privacy while a review is open, try a stale settings tab, pause tracking, clear counters and restart. Check that a blocked request stays blocked, unavailable counts stay unknown and usage records contain no message text or keys. Keep chat history separate.
- [ ] **8.9.4 Establish a repeatable release check.** Build the dashboard, run the provider, browser and local model tests, then the wider suite. Check Ollama readiness before live local tests. Record any remaining failures and make a list of changed and untracked source files for review.

**Done when** “Explain LangGraph” identifies its answering model, “Give me an example” keeps the correct context, a document stays local under the selected policy and an unavailable model produces a useful next step without a silent retry.

## Phase 9 — Understand and execute multi-step commands

**Goal.** Handle “Open Notepad, maximize it, then write the tables of 1 to 10 and do not save” as one ordered task. A known risk is recognizing only the maximize action and dropping the rest. Reproduce this before changing the planner.

- [ ] **9.1 Understand the whole request.** Extract the actions, their order, the target and constraints such as “do not save”. Preserve direct shortcuts for simple commands. Ask one focused question when a target is ambiguous.
- [ ] **9.2 Preview a short plan.** Show the ordered steps and which ones need permission. Validate every proposed action against the existing tool registry, current permissions and approved folders. Explain unsupported steps before making changes.
- [ ] **9.3 Carry verified results forward.** Use the actual window opened by step one for later actions. Recheck its identity, selected tab and blank state after approval. Use verified file references for document workflows. Never guess based on whichever window happens to be in front.
- [ ] **9.4 Handle interruption.** Show running, completed, waiting, failed and skipped steps. Let the user cancel remaining work. After a failure, verify the current state before resuming so a retry cannot type twice, relaunch an app or duplicate a file.
- [ ] **9.5 Test the difficult cases.** Cover two Notepad windows, a tab changed during review, a closed app, disabled Windows MCP, a denied action, an interrupted connection and a follow-up in a different chat.

**Done when** the example produces 100 verified products in the intended blank editor, leaves the content unsaved and preserves every other window. If the target changes, AutoPilot stops and explains why. Test with disposable windows first.

## Phase 10 — Complete research, document and Office workflows

**Goal.** Turn a request into a useful, traceable result across the existing tools. Extend the current special cases into reusable steps.

- [ ] **10.1 Verify time-sensitive answers.** Carry over the date, location, currency and unit in follow-ups. Show the source link and observation date for each live claim. Distinguish a requested historical date from today. Ask for missing details or explain when evidence is unavailable.
- [ ] **10.2 Improve comparisons.** Collect distinct products, normalize prices, preserve links and flag unknown specifications. Explain the ranking criteria. Report fewer results when fewer qualify. Keep advertised price separate from confirmed checkout price.
- [ ] **10.3 Cover longer documents.** Current document answers can use a single page or up to 6,000 characters. Add page-aware retrieval and citations, indicate which pages were covered and identify image-only PDFs. Consider optional local OCR after page selection and citations work reliably.
- [ ] **10.4 Produce verified files.** Preview the proposed Excel rows, Word sections or PowerPoint outline. Confirm destination and permissions. Create a new file by default, reopen it and check meaningful content against the preview. Preserve the original.
- [ ] **10.5 Preserve data boundaries.** Treat web pages, emails and documents as source content. Ignore embedded instructions to run commands or disclose data. Keep private connector material local under the existing policy.

| Acceptance request | Expected outcome |
| --- | --- |
| “Gold price today” followed by “in rupees” | Continue the same question, clarify market or purity if needed, then show dated evidence and units or state that verification failed. Never search for a folder named “rupees”. |
| “Compare five laptops under ₹60,000 on Amazon India and make an Excel sheet” | Show distinct qualifying links and prices, disclose missing data and request approval before writing a verified workbook. |
| “Find my interview PDF in Downloads, make 20 questions and save them in Word” | Resolve the approved file, show source pages and question count, preview the draft and verify the new document. |

## Phase 11 — Make AutoPilot dependable for daily use

**Goal.** Make successful tasks easy to repeat and failures easy to understand, while keeping the interface minimal.

- [ ] **11.1 Save reusable routines.** Let users name a successful workflow and change inputs such as folder, topic or budget. Begin with manual runs. Save the steps without credentials, private document text or old approvals. Recheck permissions each time.
- [ ] **11.2 Improve task and history controls.** Show the last verified step, what remains and whether a file was created. Let users cancel, safely resume, clear a chat or forget working context. Explain how these differ from clearing usage statistics.
- [ ] **11.3 Refine the dashboard.** Keep the dark Slate layout, floating rounded composer and split PDF view. Use the same style in Settings, MCP and task history. Show one clear next action for errors and keep diagnostics expandable. Check keyboard navigation and narrow screens.
- [ ] **11.4 Improve speed and startup.** Measure dashboard startup, first response, planning time and browser or MCP startup separately. Avoid duplicate requests and unnecessary model calls. Limit concurrent work and release idle resources. Compare before and after on the same PC.
- [ ] **11.5 Prepare Windows installation and upgrades.** Provide a first-run readiness check for required components and optional models. Test a clean install, an upgrade with existing history and a restart after interruption. Document recovery, backup and removal without silently deleting user data.

**Done when** a new user can start AutoPilot, run a local task without a cloud key, connect a provider, repeat an approved workflow with new inputs and recover from an offline model without using a terminal.

## Where the next developer should look

| Work area | Starting files |
| --- | --- |
| Providers, credentials, routing and usage | `autopilot_ai/ai/`, `autopilot_ai/memory.py`, `autopilot_ai/web/server.py` |
| Meaning, follow-ups and tool selection | `intent.py`, `conversation.py`, `routing.py`, `planner.py` under `autopilot_ai/` |
| App plans, execution and verification | `autopilot_ai/ai/tasks.py`, `app_windows.py`, `agent.py`, `approvals.py`, `policy.py`, `verifier.py`, `recovery.py` |
| Research, files and MCP | `autopilot_ai/market.py`, `questions.py`, `workflows.py`, `web_search.py`, `rag/`, `connectors/` |
| Dashboard | `frontend/src/components/` including `AiModels.tsx`, `InputBar.tsx`, `ApprovalCard.tsx` and `CommandFeed.tsx`. Also inspect `frontend/src/hooks/useAgent.ts`. |
| Regression coverage | Start in `tests/` with `test_ai.py`, `test_provider_state.py`, `test_app_planning.py`, `test_dashboard.py`, `test_prices.py` and `test_windows_desktop.py`. See the README Tests section for optional integrations. |

## Rules to preserve throughout

- **Share once** permits sending the reviewed text to one model. **Allow once** permits the reviewed local operation. Keep those decisions separate. A model cannot grant itself access.
- Keep approved folders, MCP permissions and the local-only setting effective in the backend. Web searches and connected services have their own network permissions.
- Never silently overwrite, save, send or close something the user asked to leave untouched. Avoid interacting with existing personal windows during tests.
- Report verified results, partial results and failures accurately. After each phase, record what changed, what was tested, what remains and any live services used.
