# Models and connections

[AutoPilot AI](../README.md)

[Ollama](#ollama) · [Gemini and OpenAI](#gemini-and-openai) · [MCP connections](#mcp-connections) · [Cloud accounts](#optional-cloud-connections)

## Ollama

Install [Ollama](https://ollama.com/) to use a local model. The default chat model is `qwen2.5:0.5b`. Semantic search also needs an embedding model. Download the models you need from PowerShell.

~~~powershell
ollama pull qwen2.5:0.5b
ollama pull nomic-embed-text
ollama list
~~~

In AutoPilot, use **Settings → Refresh status**. If the service is offline, **Start model** starts the installed service on the standard loopback port. It does not download missing models.

To select other installed models, set `AUTOPILOT_MODEL` and `AUTOPILOT_EMBED_MODEL` before starting the server. Refresh the workspace index after changing the embedding model.

## Gemini and OpenAI

The dashboard defaults to **Auto**. Try **Explain LangGraph in detail**, then **Give me an example**. The composer shows the expected model for general questions. Generated chat answers show which provider and model responded. No API key is required for Ollama or direct Windows tools. After updating an existing checkout, install the current requirements in the project virtual environment, rebuild the dashboard and restart the backend.

For **Gold price today**, specify the market or reply **in rupees** or **in USD** in the same session. AutoPilot searches the public web for a dated quote using the metal, date, market and unit. The Indian gold search defaults to 24K per gram. The USD search uses troy ounces. The answer identifies matching search excerpts or says when a quote cannot be verified. Check the linked source for current rates. Ordinary model answers have no live market feed.

1. Open **Settings → AI models** and expand **Gemini** or **OpenAI**. Create an API key in [Google AI Studio](https://aistudio.google.com/apikey) or the [OpenAI developer platform](https://platform.openai.com/api-keys). Paste it only in the matching password field.
2. Choose **Test connection**. The backend contacts the provider's model listing endpoint. No chat or document is sent during testing. A successful listing does not guarantee generation access, available credits or support for all output formats.
3. Select a text model and choose **Save model**. AutoPilot verifies the list again before updating Windows Credential Manager. For a saved connection, leave the key field empty to test it or switch models. To rotate the key, enter its replacement and repeat the test and save steps.
4. Select a default for answers or choose the provider in the composer for the current chat. Try **Explain supervised learning**. Review the model, message and instructions. **Share once** authorizes this specific request. **Deny** cancels without contacting the inference endpoint. A review expires after five minutes.
5. To disconnect, choose **Remove key → Confirm removal**. This deletes the local credential. Revoke the original key in the provider console if needed.

Cloud answers use the official Python SDKs, OpenAI Responses or Gemini generateContent. They can include the selected page, a document excerpt, previous answer or web text when relevant. Review the full text before sharing. Normal conversation history and the last answer can be saved in local SQLite. The browser stores the default provider name. The key is submitted to the local backend for testing and saving and is never returned by the settings API. Saved credentials are per Windows user and checkout. Other programs running as that Windows user may have access to the vault.

Embeddings, Gmail and Drive processing and the CLI keep their existing local model paths. Other tools such as web search and connected services still use their own networks and permissions. Selecting a cloud answer provider grants no desktop permission. Word exports and other changes still require their normal reviews. Cloud usage may be billed under the provider's account and data policies.

### Routing, privacy and usage

Open **Settings → AI models**. These controls persist in the local database across dashboard sessions.

- **Auto routing** lets you set separate preferences for general questions and app planning. Both default to Gemini first. If its key is missing, Auto checks OpenAI, then uses local processing. Choose OpenAI first to reverse that order, or choose Ollama for questions and local shortcuts for app planning.
- **AI privacy** defaults to **Review every request**. Auto keeps document and tool context local. Select a cloud model explicitly to review and share an excerpt. **Keep context local** also keeps previous answers local even with a cloud model selected. New questions and app commands still require review before sharing. **Local AI only** blocks dashboard cloud generation, cloud planning and key tests. Web searches and connected tools have separate permissions.
- **If unavailable** defaults to **Ask before switching**. After a temporary outage, timeout or rate limit, Auto can offer one other connected cloud model, or Ollama for questions. Each switch requires a new approval. Choose **Stop** to disable offers. Denials, rejected keys and manually selected models never trigger a backup request.
- **Model usage** shows dashboard generation and planning attempts by model for today or the last 7 or 30 UTC days. It includes failures, average request time and available token counts. A backup counts as a separate attempt. Key tests, direct tools and approval wait time are excluded. Tracking starts enabled. Turn off **Track usage locally** to pause it or use **Clear usage** to remove the counters. They contain no prompts, replies or API keys. Chat history is separate. Check the provider's billing page for charges.

### Troubleshooting

The hint under the composer estimates the route for common requests as you type. Drafts stay in your browser until you submit. The actual cloud review names the model and shows the outgoing text. For question follow-ups such as **Give me an example**, this can include the original question and the previous answer. Use **Keep context local** to handle those follow-ups with Ollama. **Forget context** clears the topic without deleting saved history.

| Situation | What to do |
| --- | --- |
| A manually selected provider is disconnected | Choose **Open AI settings** to reconnect it, or choose **Auto** yourself. Changing the composer affects this chat. Change **Default for answers** for new chats. |
| A key is rejected | Check or replace it in **Settings → AI models**. No backup request is made. |
| A request times out or hits a rate limit | Check the service and quota. Auto can offer one backup for review. The first attempt may still count toward usage. |
| Ollama is offline or a model is missing | Start Ollama from the dashboard and check the model status in Settings. Send the request again when ready. |
| Privacy settings changed during review | Reopen Settings, verify the current policy and submit again. A stale review cannot authorize a new request. |

## MCP connections

AutoPilot hosts seven bundled local MCP servers using the official Python SDK over stdio. All start disabled. The same saved permissions apply to the dashboard and CLI. Run the normal Python dependency install and frontend build after updating. Git needs a trusted Git installation on PATH. Playwright needs [Chromium](development.md#manual-setup).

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

**Choosing a destination.** Try **Create budget.xlsx with Item,Cost; Hosting,99 and save it to desktop**. Check the full target and data, then choose **Allow once**. AutoPilot asks Windows for the actual Desktop, including a Desktop redirected to OneDrive. A synced folder may upload files through your sync client. You can also specify Documents, Downloads or the workspace. An explicit destination applies to one new Word, Excel or PowerPoint file. It does not add the folder to the approved list. If the filename is already taken there, review the suggested numbered filename. If the target changes after preview, request a new preview.

**Microsoft Office** works locally on saved files, even without desktop Office. Read and Open extract text from approved folders. Use quotes around paths with spaces. Every write requires approval and a new filename. The workspace is the default destination. Append also works for spreadsheet rows and slides. Edits use a saved source in the workspace and stop if its contents change after preview. Check complex formatting and charts in the copy, as the file libraries may omit unsupported features. Excel inputs are literal values and formulas are never calculated. Files are limited to 10 MB and must use standard .docx, .xlsx or .pptx format. Encrypted files, macros and embedded objects are unsupported.

Link and field labels depend on the target page. Each call uses a new script-free browser context. Sites requiring JavaScript, credentials, pop-ups or form submission may not work. Use non-sensitive sample text. The normal SQLite task history may include your inputs, diffs, page text, window titles, control labels and document contents. The connection activity log omits arguments and results.

**Ready** means enabled and waiting. A task or test starts the selected server, which stays **Connected** until disabled, reconfigured, or idle for 120 seconds. After an error check the target and connection permissions and test again. AutoPilot never automatically replays a click or field preview. Configuration lives under **data/mcp/**. The dashboard accepts the bundled profiles only. It cannot install packages, run arbitrary server commands, or attach remote servers.

## Optional cloud connections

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
