import { ArrowUp, ArrowUpRight, ChevronDown, FileSearch, FileText, FolderOpen, Globe, LoaderCircle, Monitor, Search, NotepadText, Plus, Sheet, Terminal, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import type { PlannerMode, RunOptions } from "../lib/types";
import type { DocumentControls } from "../lib/documents";
import Modal from "./Modal";
import { autoProvider, providerNames, ProviderOptions, useModels } from "./AiModels";

export interface ComposerOptions {
  documents: DocumentControls;
  launcher: boolean;
  closeLauncher: () => void;
}
interface InputBarProps extends ComposerOptions {
  openSettings: () => void;
  previousDocument: boolean;
  welcome: boolean;
  isRunning: boolean;
  isConnected: boolean;
  approval: boolean;
  loading: boolean;
  onSubmit: (goal: string, options: RunOptions) => void;
}

const actions = [
  { label: "Browse files", goal: "List files in workspace", Icon: FolderOpen },
  { label: "Find PDFs", goal: "Find PDFs", Icon: FileSearch },
  { label: "Create sheet", goal: "Create budget.xlsx with Item,Cost; Hosting,99 and save it to workspace", Icon: Sheet },
  { label: "List windows", goal: "List open windows", Icon: Monitor },
  { label: "Open Notepad", goal: "Open Notepad", Icon: NotepadText },
  { label: "Inspect window", goal: "Inspect active window", Icon: Monitor },
  { label: "Run a command", goal: "Run dir command in workspace", Icon: Terminal },
  { label: "Open a webpage", goal: "Open https://example.com", Icon: Globe },
  { label: "Search the web", goal: "Search the web for Python 3.12 release notes", Icon: Search },
];

// A hint only. Drafts stay in the browser until submission. The server chooses
// the actual route and reviews the exact text before any cloud request.
function routeHint(text: string, document: boolean, previousDocument: boolean) {
  text = text.replace(/^(?:(?:hey|hi|bro|autopilot|pl[sz]|please|kindly|(?:can|could|would) (?:you|u))[, ]+)+/i, "");
  if (!document && /^(?:(?:open|launch|start) (?:a new )?notepad.*)?(?:type|insert|put|write|add) (?:the text |text )?["“']/i.test(text)
      && /\bnotepad\b/i.test(text)) return "Notepad text";
  if (document || /\b[\w.-]+\.pdf\b/i.test(text) || /\bopen(?:ed)?\b.*\bpdf\b/i.test(text))
    return "Document questions";
  if (/^(?:list|show|display) (?:me )?(?:all )?(?:my |the )?(?:open |visible )?(?:windows|apps)[.?!]?$/i.test(text)) return "Window list";
  if (/^(?:open|launch) (?:notepad|calculator|chrome|edge|paint|explorer)[.!]?$/i.test(text))
    return "Local launch";
  if (/\b(?:open|start|launch)\s+(?:a new )?notepad\b/i.test(text) &&
      /\b(?:maximi[sz]e|minimi[sz]e|restore|focus|tables?)\b/i.test(text))
    return "App steps";
  if (/^(?:in )?(?:rupees|inr|usd|dollars)[?.!]?$/i.test(text) ||
      (/^(?:tell me|give me|show me|what|how much|gold|silver|today|current|latest|price|rate|cost|(?:18|22|24)\s*k)\b/i.test(text)
        && /\b(?:gold|silver)\b/i.test(text) && /\b(?:prices?|rates?|cost|worth|how much)\b/i.test(text)))
    return "Public quote";
  if (/^(?:give (?:me )?(?:an?|another|one more) example|tell me more|make (?:it|that|this) |explain (?:it|that)|what about |translate (?:it|that) |summari[sz]e it)/i.test(text))
    return previousDocument ? "Document follow-up" : "Question follow-up";
  if (!/^(?:what|how|why|when|where|explain|describe|tell me about)\b/i.test(text)
      && /\b(?:notepad|calculator|chrome|edge|paint|explorer|(?:minimize|maximize|restore|focus) it)\b/i.test(text))
    return "App planning";
  return "General questions";
}

export default function InputBar({ welcome, isRunning, isConnected, approval, loading, onSubmit, documents, launcher, closeLauncher, previousDocument, openSettings }: InputBarProps) {
  const [goal, setGoal] = useState("");
  const {profiles,current,localModel,policy} = useModels();
  type Mode = PlannerMode | "gemini" | "openai" | "local";
  const [mode,setMode] = useState<Mode | null>(null);
  const locked = policy?.privacy==="local";
  const active = locked ? "local" : mode ?? (current==="ollama" ? "local" : current);
  const provider = active==="gemini" || active==="openai" || active==="auto" ? active : "ollama";
  const planner = active==="gemini" || active==="openai" || active==="local" ? "auto" : active;
  useEffect(()=>setMode(null),[current]);
  const input = useRef<HTMLTextAreaElement>(null);

  const file = useRef<HTMLInputElement>(null);
  const [menu, setMenu] = useState(false);
  const [command, setCommand] = useState("");
  const busy = isRunning || approval || loading;
  const {source, excerpt} = documents;
  function usesPage(value: string) {
    return !!source && (!!source.file || (!/\.pdf\b/i.test(value) &&
      /^(what|who|where|when|which|why|how|explain|summari[sz]e (it|this|the (file|document|pdf|page))|describe|quiz|tell me|(?:prepare|generate|give me|create|make|ask me|list) (?:\d+|some|five|ten|twenty) (?:interview |practice |quiz )?questions)\b/i.test(value)));
  }
  function hint() {
    const value = goal.trim();
    const route = routeHint(value,usesPage(value) || (!value && !!source),previousDocument);
    if (route==="Window list") return "Windows · List visible windows";
    if (route==="Local launch") return "Windows · Local app launch";
    if (route==="App steps") return "Windows · Review each step before it runs";
    if (route==="Notepad text") return "Notepad · Review text before insertion";
    if (route==="Public quote") return "Market quotes · Public web search";
    if (!policy) return "Check AI settings for model availability";
    const document = route==="Document questions" || route==="Document follow-up";
    const local = locked || (document && provider==="auto") ||
      (policy.privacy==="no_context" && (document || route==="Question follow-up"));
    const preferred = route==="App planning" ? policy.planning : policy.questions;
    const expected = local ? "ollama" : provider==="auto" ? autoProvider(preferred,profiles) : provider;
    const prefix = locked ? "Local AI only" : route;
    if (expected==="ollama") return route==="App planning" ? "App planning · Local shortcuts"
      : [prefix,"Ollama",localModel].filter(Boolean).join(" · ");
    const profile = profiles[expected];
    if (!profile?.configured) return providerNames[expected]+" · Check connection in Settings → AI models";
    return [prefix,providerNames[expected],profile.model,"Review before sharing"].join(" · ");
  }
  const close = () => {setMenu(false);closeLauncher();setCommand("")};
  useEffect(() => {
    const field = input.current!;
    function size() {
      field.style.height = "auto";
      field.style.height = field.scrollHeight + "px";
    }
    size();
    const observer = new ResizeObserver(size);
    observer.observe(field.parentElement!);
    return ()=>observer.disconnect();
  }, [goal, welcome]);

  const fill = (text: string) => {
    close();
    setGoal(text);
    requestAnimationFrame(()=>input.current?.focus());
  };
  const submit = (event: FormEvent, text: string) => {
    event.preventDefault();
    const value = text.trim();
    if (!value || busy || !isConnected) return;
    if (launcher) close();
    // File questions use only the bounded excerpt. Explicit PC operations keep the normal approval flow.
    const question = usesPage(value);
    if (question && source && !excerpt) {documents.open(source);return}
    onSubmit(value, {planner,provider,...(question?{document_text:excerpt,citation:{id:documents.id,page:documents.page}}:{})});
    if (!launcher) setGoal("");
  };
  const canSend = !busy && isConnected;
  return <div className={welcome ? "welcome" : "dock"}>
    <div className="compose-width">
      {welcome && <h1>What can I help you do?</h1>}
      {source && <div className="attachment">
        <button onClick={()=>documents.open(source)} title="Open document preview"><FileText size={15}/>
          <span className="truncate">{source.name}</span>{source.file || source.sha256 ? " · p. "+documents.page : ""}</button>
        <button aria-label="Remove document" onClick={documents.detach}><X size={15}/></button>
      </div>}
      <form className="composer" onSubmit={e=>submit(e,goal)}>
        <button type="button" className="icon-button actions-button" aria-label="Quick actions" title="Attach PDF or choose an action" onClick={()=>setMenu(true)}><Plus size={18}/></button>
        <textarea ref={input} aria-label="What should I do?" rows={1} value={goal}
          placeholder={approval ? "Review the request to continue" : source ? "Ask about this document…" : welcome ? "Ask AutoPilot anything…" : "Ask a follow-up…"}
          maxLength={2000} onChange={event => setGoal(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) submit(event,goal);
          }}/>
        <label className="planner">
          <select aria-label="Planner" disabled={busy || locked} value={active} onChange={event => setMode(event.target.value as Mode)}>
            <option value="auto">Auto</option>
            <option value="local">Local · Ollama</option>
            <ProviderOptions selected={provider}/>
            <optgroup label="Local planners">
              <option value="ollama">Ollama planner</option>
              <option value="heuristic">Heuristic</option><option value="langgraph">LangGraph</option>
            </optgroup>
          </select><ChevronDown size={13}/>
        </label>
        {goal.length>1750 && <small>{goal.length}/2000</small>}
        <button type="submit" disabled={!goal.trim() || !canSend || (!!source?.file && !excerpt)} aria-label={isRunning ? "Agent is running" : "Send goal"}
          title="Enter to send · Shift+Enter for a new line" className="send">
          {isRunning ? <LoaderCircle className="animate-spin" size={19}/> : <ArrowUp size={20} strokeWidth={2.3}/>}
        </button>
      </form>
      {planner==="auto" && (!busy || goal) && <p className="compose-note">{hint()}</p>}
      {source?.file && <p className="compose-note">{excerpt?"Questions use this page. Remove the PDF to run other tasks.":"Waiting for readable page text. Open the preview to change pages."}</p>}
      {!isConnected && <p role="status" className="offline">Waiting for the local agent. You can keep typing.</p>}
      {welcome && <div className="starters">
        {actions.slice(0,4).map(({ label, goal, Icon }) =>
          <button key={label} type="button" onClick={() => fill(goal)} title={goal}><Icon size={15}/>{label}</button>)}
      </div>}
      {welcome && <button className="setup-link" onClick={openSettings}>Check setup</button>}
    </div>
    <input hidden type="file" ref={file} accept=".pdf,application/pdf" aria-label="Attach PDF" onChange={e=>{
      const picked = e.target.files?.[0]; e.target.value=""; if (picked) documents.attach(picked);
    }}/>
    {(menu || launcher) && <Modal title={launcher?"Quick launcher":"Quick actions"} close={close}>
      {launcher ? <form className="launch" onSubmit={e=>submit(e,command)}>
        <input autoFocus aria-label="Quick command" value={command} maxLength={2000} placeholder="Ask or run a task" onChange={e=>setCommand(e.target.value)}/>
        <button className="send" disabled={!canSend || !command.trim()} aria-label="Run command"><ArrowUp size={18}/></button>
      </form> : <p>Choose a prompt to edit before sending.</p>}
      <button className="prompt" disabled={busy} onClick={()=>{close();file.current?.click()}}><FileText size={17}/>Attach PDF<small>Local · 32 MB</small></button>
      {actions.map(({ label, goal, Icon }) => <button className="prompt" key={label} onClick={() => fill(goal)}>
        <Icon size={17}/>{label}<ArrowUpRight size={15}/>
      </button>)}
    </Modal>}
  </div>;
}
