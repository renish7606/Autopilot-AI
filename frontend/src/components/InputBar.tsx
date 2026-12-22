import { ArrowUp, ArrowUpRight, ChevronDown, FileSearch, FolderOpen, Globe, LoaderCircle, Monitor, Search, NotepadText, Sparkles, Terminal, Zap, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import type { PlannerMode, RunOptions } from "../lib/types";
import FlightMark from "./FlightMark";

interface InputBarProps {
  welcome: boolean;
  isRunning: boolean;
  isConnected: boolean;
  approval: boolean;
  loading: boolean;
  onSubmit: (goal: string, options: RunOptions) => void;
}

const actions = [
  { label: "Browse files", goal: "List files in workspace", Icon: FolderOpen, color: "#77b3ff" },
  { label: "Find PDFs", goal: "Find PDFs", Icon: FileSearch, color: "#bd9aff" },
  { label: "Open Notepad", goal: "Open Notepad", Icon: NotepadText, color: "#59dbba" },
  { label: "Inspect window", goal: "Inspect active window", Icon: Monitor, color: "#f6b575" },
  { label: "Run a command", goal: "Run dir command in workspace", Icon: Terminal },
  { label: "Open a webpage", goal: "Open https://example.com", Icon: Globe },
  { label: "Search the web", goal: "Search the web for Python 3.12 release notes", Icon: Search },
];

export default function InputBar({ welcome, isRunning, isConnected, approval, loading, onSubmit }: InputBarProps) {
  const [goal, setGoal] = useState("");
  const [planner, setPlanner] = useState<PlannerMode>("auto");
  const input = useRef<HTMLTextAreaElement>(null);
  const menu = useRef<HTMLDialogElement>(null);
  const busy = isRunning || approval || loading;

  useEffect(() => {
    const field = input.current!;
    field.style.height = "auto";
    field.style.height = field.scrollHeight + "px";
  }, [goal]);

  const fill = (text: string) => {
    menu.current?.close();
    setGoal(text);
    input.current?.focus();
  };

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const value = goal.trim();
    if (!value || busy || !isConnected) return;
    onSubmit(value, { planner });
    setGoal("");
  };

  return <div className={welcome ? "welcome" : "dock"}>
    <div className="compose-width">
      {welcome && <div className="welcome-art">
        <FlightMark hero/>
        <h1>What can I help you do?</h1>
        <p>Ask a question, summarize a document, or control apps on your PC.</p>
      </div>}
      <form className="composer" onSubmit={submit}>
        <textarea ref={input} aria-label="What should I do?" rows={1} value={goal}
          placeholder={approval ? "Review the request above to continue" : welcome ? "Ask AutoPilot to do something…" : "Ask a follow-up or start another task…"}
          maxLength={2000} onChange={event => setGoal(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              submit();
            }
          }}/>
        <div className="composer-tools">
          <label className="planner">
            <Sparkles size={15}/>
            <select aria-label="Planner" value={planner} onChange={event => setPlanner(event.target.value as PlannerMode)}>
              <option value="auto">Auto</option><option value="ollama">Ollama</option>
              <option value="heuristic">Heuristic</option><option value="langgraph">LangGraph</option>
            </select><ChevronDown size={13}/>
          </label>
          <button type="button" className="actions-button" onClick={() => menu.current?.showModal()}><Zap size={15}/>Quick actions</button>
          {goal.length > 1750 && <small>{goal.length}/2000</small>}
          <button type="submit" disabled={!goal.trim() || busy || !isConnected} aria-label={isRunning ? "Agent is running" : "Send goal"}
            title="Enter to send · Shift+Enter for a new line" className="send">
            {isRunning ? <LoaderCircle className="animate-spin" size={19}/> : <ArrowUp size={20} strokeWidth={2.3}/>}
          </button>
        </div>
      </form>
      {!isConnected && <p role="status" className="offline">Waiting for the local agent. You can keep typing.</p>}
      {welcome && <div className="starters">
        {actions.slice(0,4).map(({ label, goal, Icon, color }) =>
          <button key={label} type="button" onClick={() => fill(goal)} title={goal}>
            <Icon size={21} color={color}/><ArrowUpRight className="corner" size={15}/>{label}
          </button>)}
      </div>}
    </div>
    <dialog className="actions-dialog" aria-label="Quick actions" ref={menu}
      onClick={event => { if (event.target === menu.current) menu.current.close(); }}>
      <div>
        <div className="panel-title">Quick actions<button className="icon-button" aria-label="Close actions" onClick={() => menu.current?.close()}><X size={18}/></button></div>
        <p>Choose a prompt to edit before sending.</p>
        {actions.map(({ label, goal, Icon, color }) => <button className="prompt" key={label} onClick={() => fill(goal)}>
          <Icon size={18} color={color}/>{label}<ArrowUpRight size={15}/>
        </button>)}
      </div>
    </dialog>
  </div>;
}
