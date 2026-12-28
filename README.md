<div align="center">

# AutoPilot AI

**A local-first Windows assistant for files, documents and desktop tasks**

[Quick start](#quick-start) · [Example requests](#example-requests) · [User guide](docs/usage.md) · [Connections](docs/connections.md) · [Development](docs/development.md)

</div>

AutoPilot turns plain-language requests into actions on your PC. Ask it to find a PDF, create an Excel workbook or open an application. Review the proposed changes in chat, then check the result in **Tasks**.

![AutoPilot dashboard with a sample request to create an Excel workbook on the Windows Desktop](docs/images/dashboard.png)

## Quick start

You need **Windows 10 or 11**, **Python 3.10+**, and **Node.js with npm**. Choose a writable folder for the project. The first setup downloads dependencies.

1. [Download the source](https://github.com/renish7606/Autopilot-AI/archive/refs/heads/main.zip) and extract it, or clone the repository.
2. Double-click **`Start AutoPilot.cmd`**. Confirm the installation when prompted. Choose Chromium if you plan to use browser automation.
3. Keep the launcher open. Visit [the local dashboard](http://127.0.0.1:8000/) if it doesn't open automatically.
4. Select **Check setup**, then send `List files in workspace`. An empty workspace is a valid first result.

Basic file tasks work without an API key or a running language model. For local AI, [configure Ollama](docs/connections.md#ollama). For cloud answers, connect Gemini or OpenAI in **Settings → AI models**.

## Example requests

| Goal | Try this in chat | Requires |
| --- | --- | --- |
| Check folder access | `List approved directories` | Local tools |
| Find documents | `Find PDF files in Downloads` | [Folder access](docs/usage.md#folder-access) |
| Continue a search | `Read the second one` | Previous search results |
| Summarize a PDF | `Summarize report.pdf` | Readable text and a model |
| Inspect the desktop | `List open windows` | Windows connection |
| Run a sequence | `Open Notepad, maximize it, then write the tables of 1 to 10 and do not save` | Windows connection with window controls |
| Create a spreadsheet | `Create budget.xlsx with Item,Cost; Hosting,99 and save it to Desktop` | Microsoft Office connection and Excel write permission |
| Inspect a repository | `Show Git status` | Local Git connection |

### Review a multi-step task

Open **MCP connections → Windows**, select **Focus, minimize, maximize or restore**, and enable the connection. Try the Notepad example above. The checklist shows all three steps before the first change. Choose **Allow once** for each step you want to run. **Deny** stops the remaining steps and keeps completed work.

AutoPilot calculates the products locally, checks that the same blank tab is selected, then reads back the inserted text. It leaves the tab unsaved. For a literal draft, try `Open Notepad and type "Buy milk, bread and tea"`. A generated draft may also need a separate **Share once** decision.

Sequences support up to six steps in one app, with an optional launch first, window adjustments, and one optional Notepad draft last. If a review disconnects after launch, type `retry` in the same chat. AutoPilot checks the window again and requests fresh approval. A restart clears the pending sequence.

### Create your first workbook

Open **MCP connections → Microsoft Office**, select **Create or edit Excel workbooks**, and enable the connection. Send the spreadsheet request above.

Check the full destination and both rows before choosing **Allow once**. AutoPilot uses your Windows Desktop location, including a Desktop redirected to OneDrive. If the name is taken there, it proposes a numbered filename. After writing, it reopens the workbook to verify the cells.

### Repeat a task

After a successful operation, open **Routines**, select the operation and give it a name. Run it with new inputs whenever you need it. A routine stores its name and operation type. Each run checks current permissions and requests any required approvals again.

## How AutoPilot handles requests

| Stage | What happens |
| --- | --- |
| Interpret | Supported commands can run directly. A configured model can help interpret questions and app requests. |
| Review | The backend checks the tool, arguments and folder permissions. Sensitive actions show a preview. |
| Execute | AutoPilot runs the approved operation through a local tool or a Model Context Protocol (MCP) connection. |
| Verify | AutoPilot checks the result where supported. **Tasks** shows what finished and **Inspector** shows the evidence. |

## Privacy and control

- **Allow once** approves a specific operation. **Share once** sends the reviewed text to the displayed AI provider. Cloud usage may incur charges.
- **Local AI only** keeps model requests local. Web searches, connected accounts and synced folders can still transfer data.
- **Stop** takes effect at a safe point. Completed actions remain in place. Check **Tasks** before retrying interrupted work.
- Chat history can contain document text and tool output. Keep `data/` and its backups private. AutoPilot stores saved provider keys in Windows Credential Manager.

> [!IMPORTANT]
> Approved shell commands run with your Windows account permissions. Review each command carefully. The command runner does not provide an operating-system sandbox.

## Documentation

| Guide | Topics |
| --- | --- |
| [Using AutoPilot](docs/usage.md) | Chat, PDFs, folder access, routines, task history and the CLI |
| [Models and connections](docs/connections.md) | Ollama, Gemini, OpenAI, permissions and the seven bundled MCP servers |
| [Windows maintenance](docs/usage.md#updates-and-recovery) | Updates, backups, recovery and removal |
| [Development and testing](docs/development.md) | Python and React setup, local development, release checks and benchmarks |
| [Known limitations](docs/usage.md#known-limitations) | Scanned PDFs, restricted sites, desktop controls and search indexing |
