import { createElement, useEffect, useRef, useState } from "react";
import { Cable, Files, GitBranch, Github, Mail, Cloud, Globe, Monitor, LoaderCircle, RefreshCw, X } from "lucide-react";

const connections = {
  git: { icon: GitBranch, description: "Read a trusted local repository. AutoPilot cannot commit, push or delete through this connection." },
  playwright: { icon: Globe, description: "Read public pages in a fresh, script-free Chromium tab. Same-host link clicks and field previews need approval. Forms cannot be submitted." },
  windows: { icon: Monitor, description: "Use exact window titles. AutoPilot can inspect control labels and change window states or standard Windows checkboxes after approval." },
  office: { icon: Files, description: "Read Office files in approved folders. Save in the workspace or approve a new file on Desktop, in Documents or in Downloads. Originals stay unchanged." },
  github: { icon: Github, description: "Read repository details, issues and pull requests. Public repositories work without a token." },
  gmail: { icon: Mail, description: "Read and search Gmail. Use a local model for summaries and reply drafts. No mail is sent or saved to Gmail." },
  drive: { icon: Cloud, description: "Search filenames and read Google Docs, Slides, the first sheet of a spreadsheet, or text files. Drive access is read-only." },
};

interface Tool {
  name: string;
  description: string;
  approval: boolean;
  discovered: boolean;
  example: string;
}

interface Profile {
  id: keyof typeof connections;
  name: string;
  status: "ready" | "connected" | "disabled" | "error";
  enabled: boolean;
  signed_in: boolean;
  error: string | null;
  allowed_tools: string[];
  tools: Tool[];
  repository: string;
  idle_seconds: number;
  logs: { time: string; event: string }[];
}

async function request<T>(path = "", method = "GET", body?: object): Promise<T> {
  const response = await fetch("/api/mcp" + path, {
    method, headers: { "X-AutoPilot-MCP": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the connection settings.");
  return data;
}

function ConnectionSettings({ profile, folders, onUpdate }: {
  profile: Profile; folders: string[]; onUpdate: (value: Profile) => void;
}) {
  const [allowed, setAllowed] = useState(profile.allowed_tools.length
    ? profile.allowed_tools : profile.tools.filter(t => !t.approval).map(t => t.name));
  const [repository, setRepository] = useState(profile.repository);
  const [pending, setPending] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const { icon: Icon, description } = connections[profile.id];
  const git = profile.id === "git";
  const google = profile.id === "gmail" || profile.id === "drive";
  const cloud = google || profile.id === "github";
  const credential = useRef<HTMLInputElement>(null);
  const dirty = repository !== profile.repository || allowed.length !== profile.allowed_tools.length
    || allowed.some(name => !profile.allowed_tools.includes(name));

  async function account(remove: boolean) {
    setPending(remove ? "remove" : "account");
    setNotice("");
    setError("");
    try {
      const input = credential.current;
      let data;
      if (!remove && google) {
        const file = input?.files?.[0];
        if (!file || file.size > 16384) throw new Error("Choose your Google Desktop client JSON file.");
        try { data = JSON.parse(await file.text()); }
        catch { throw new Error("Choose a valid JSON file."); }
      } else if (!remove) {
        data = { token: input?.value.trim() };
      }
      if (input) input.value = "";
      const next = await request<Profile>("/" + profile.id + "/account", remove ? "DELETE" : "POST", data);
      onUpdate(next);
      setNotice(remove ? "Credentials removed from this PC. Connection disabled."
        : "Credentials saved. Review the permissions below.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update account access.");
    } finally {
      setPending("");
    }
  }

  async function apply(action: "save" | "disable" | "test") {
    setPending(action);
    setError("");
    setNotice("");
    try {
      const path = "/" + profile.id;
      const next = action === "test" ? await request<Profile>(path + "/test", "POST")
        : await request<Profile>(path, "PUT", action === "disable"
          ? { enabled: false, allowed_tools: profile.allowed_tools, repository: profile.repository }
          : { enabled: true, allowed_tools: allowed, repository: repository.trim() });
      onUpdate(next);
      setAllowed(next.allowed_tools);
      setRepository(next.repository);
      setNotice(action === "test" ? "Connection verified. All expected tools were discovered."
        : action === "disable" ? "Connection disabled." : "Permissions saved. The server will start on demand.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach the connection manager.");
    } finally {
      setPending("");
    }
  }

  return <div className="mcp-content">
    <div className="mcp-heading">
      <Icon size={20}/>
      <h3>{profile.name}</h3>
      <span className={"mcp-status " + profile.status}>{profile.status}</span>
    </div>
    <p>{description}</p>
    {git && <label className="repo-path">Repository folder
      <input list="repo-folders" placeholder="Use the current workspace" value={repository}
        maxLength={1024} disabled={!!pending} onChange={e => setRepository(e.target.value)}/>
      <datalist id="repo-folders">{folders.map(folder => <option key={folder} value={folder}/>)}</datalist>
      <small>Use the full path of a repository inside an approved folder. Leave blank to use the workspace.</small>
    </label>}
    {cloud && <div className="mcp-account">
      {profile.signed_in ? <div className="mcp-buttons">
        <span>Saved in Windows Credential Manager</span>
        <button disabled={!!pending} onClick={() => void account(true)}>Disconnect account</button>
      </div> : <>
        <label className="repo-path">{google ? "Google Desktop OAuth client JSON" : "Fine-grained GitHub token (optional)"}
          {google ? <input ref={credential} type="file" accept=".json,application/json" disabled={!!pending}/>
            : <input ref={credential} type="password" autoComplete="off" placeholder="github_pat_…" disabled={!!pending}/>}
          <small>{google ? "Enable the " + (profile.id === "gmail" ? "Gmail" : "Drive") + " API in Google Cloud and choose a Desktop app client. Sign-in opens in your browser."
            : "For private repositories, grant read access only to the repositories and tools you need."}</small>
        </label>
        <div className="mcp-buttons">
          <button disabled={!!pending} onClick={() => void account(false)}>{google ? "Sign in with Google" : "Save token"}</button>
          {pending === "account" && google && <span role="status">Complete sign-in in your browser…</span>}
        </div>
      </>}
    </div>}
    <fieldset disabled={!!pending}>
      <legend>Tool permissions</legend>
      {profile.tools.map(tool => <label className="permission" key={tool.name} title={tool.discovered ? "Discovered · " + tool.name : tool.name}>
        <input type="checkbox" checked={allowed.includes(tool.name)} aria-label={tool.description}
          onChange={e => setAllowed(e.target.checked ? [...allowed, tool.name] : allowed.filter(t => t !== tool.name))}/>
        <span>{tool.description}<code>{tool.example}</code></span>
        <small className={tool.approval ? "review" : ""}>{tool.approval ? "Ask first" : "Read only"}</small>
      </label>)}
    </fieldset>
    {google && profile.signed_in && <p>{profile.id === "gmail" ? "Try “Summarize Gmail message ID” or “Draft a reply to Gmail message ID”." : "Try “Summarize Drive file ID”."} Replace ID with one from search results.</p>}
    {cloud && <p>Requests go to {profile.name}. Search terms and results stay out of saved task history.</p>}
    {!git && !cloud && <p>{profile.id === "playwright" && "Use sample text only. "}Task history can contain prompts and tool results. Avoid sensitive information.</p>}
    <div className="mcp-buttons">
      <button className="primary" disabled={!!pending || (google && !profile.signed_in) || !allowed.length || (profile.enabled && !dirty)}
        onClick={() => void apply("save")}>{profile.enabled ? "Save permissions" : "Enable connection"}</button>
      <button disabled={!!pending || !profile.enabled || dirty} onClick={() => void apply("test")}>Test connection</button>
      {profile.enabled && <button disabled={!!pending} onClick={() => void apply("disable")}>Disable</button>}
    </div>
    {pending && <div className="progress" role="status"><LoaderCircle size={15} className="animate-spin"/>{pending === "test" ? "Connecting and checking tools…" : "Updating…"}</div>}
    {notice && !profile.error && <p role="status">{notice}</p>}
    {(error || profile.error) && <p role="alert">{error || profile.error}</p>}
    <details className="mcp-log">
      <summary>Connection activity</summary>
      {!profile.logs.length && <p>No activity yet.</p>}
      {profile.logs.map((entry, index) => <p key={index}><time>{new Date(entry.time).toLocaleTimeString()}</time> {entry.event}</p>)}
    </details>
    <p className="mcp-note">Local stdio · Stops after {profile.idle_seconds} seconds of inactivity</p>
  </div>;
}

export default function McpPanel({ folders, requestOpen, onOpen }: {
  folders: string[]; requestOpen: {id:string} | null; onOpen: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [selected, setSelected] = useState("git");
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!requestOpen || !Object.prototype.hasOwnProperty.call(connections, requestOpen.id)) return;
    setSelected(requestOpen.id);
    setOpen(true);
    dialog.current?.showModal();
  }, [requestOpen]);

  useEffect(() => {
    if (!open) return;
    onOpen();
    let active = true;
    const refresh = async () => {
      try {
        const data = await request<{servers: Profile[]}>();
        if (active) { setProfiles(data.servers); setError(""); }
      } catch {
        if (active) setError("Cannot load connections. Check the local server.");
      }
    };
    void refresh();
    const timer = window.setInterval(refresh, 6000);
    return () => { active = false; window.clearInterval(timer); };
  }, [open, onOpen]);

  const profile = profiles.find(p => p.id === selected);
  return <>
    <button aria-label="MCP connections" title="MCP connections" className="nav-button mcp-entry" onClick={() => { setOpen(true); dialog.current?.showModal(); }}><Cable size={18}/><span>MCP connections</span></button>
    <dialog ref={dialog} className="mcp-dialog scroll" aria-label="MCP connections" onClose={() => { setOpen(false); setProfiles([]); }}>
      <div className="panel-title"><span>MCP connections</span>
        <button className="icon-button" onClick={() => dialog.current?.close()} aria-label="Close MCP connections"><X size={18}/></button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!profile && !error && <div className="progress"><RefreshCw size={14} className="animate-spin"/>Loading connections…</div>}
      <div className="mcp-selector">
        {profiles.map(item => <button key={item.id} aria-label={item.name} aria-pressed={selected === item.id} onClick={() => setSelected(item.id)}>
          {createElement(connections[item.id].icon, {size: 16})}{item.id === "office" ? "Office" : item.name}
          <i className={"profile-dot " + item.status} title={item.status}/>
        </button>)}
      </div>
      {profile && <ConnectionSettings key={profile.id} profile={profile} folders={folders}
        onUpdate={value => setProfiles(current => current.map(item => item.id === value.id ? value : item))}/>}
    </dialog>
  </>;
}
