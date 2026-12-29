import { useEffect, useRef, useState } from "react";
import { ArrowDown, LoaderCircle, FileText } from "lucide-react";
import type { AgentEvent, HistoryEntry, RunOptions, ApprovalHandler, StepReport } from "../lib/types";
import { action } from "../hooks/useDashboard";
import ApprovalCard, { PlanProgress } from "./ApprovalCard";
import FlightMark from "./FlightMark";
import { providerNames } from "./AiModels";
import { documentFrom } from "../lib/documents";
import InputBar, { type ComposerOptions } from "./InputBar";
import StepCard from "./StepCard";

interface CommandFeedProps extends ComposerOptions {
  openSettings: () => void;
  openConnection: (id:string) => void;
  startModel?: () => void;
  starting: boolean;
  events: AgentEvent[];
  history: HistoryEntry[];
  loading: boolean;
  isRunning: boolean;
  isConnected: boolean;
  pendingApproval: AgentEvent | null;
  onSubmit: (goal: string, options: RunOptions) => void;
  onApprove: ApprovalHandler;
  onPause: ApprovalHandler;
  onDeny: ApprovalHandler;
}

function AnswerSource({report}: {report: unknown}) {
  if (!report || typeof report!=="object") return null;
  if ("planner" in report && report.planner==="market") return <small>Public web search</small>;
  if (!("provider" in report && "model" in report) || typeof report.model!=="string") return null;
  const id = report.provider;
  const reason = "route_reason" in report && typeof report.route_reason==="string" ? report.route_reason : "";
  return id==="gemini" || id==="openai" || id==="ollama"
    ? <><small title={reason}>{providerNames[id]} · {report.model}</small>
      {"fallback" in report && typeof report.fallback==="string" &&
        <small className="fallback-reason">Approved fallback · {report.fallback}</small>}</> : null;
}

function prettyStatus(status: string): string {
  return status.replace(/_/g, " ").replace(/^./, (character: string) => character.toUpperCase());
}

function UnsupportedCard({ message, run }: { message: string; run?: (goal:string)=>void }) {
  return <article className="notice-card">
    <h3 className="text-sm font-medium text-zinc-200">Not supported yet</h3>
    <p className="mt-2 text-sm leading-6 text-zinc-400">{message}</p>
    <p className="mt-3 text-xs font-medium text-zinc-400">Try a supported request:</p>
    <div className="choices">
      {["List files in workspace", "List approved directories", "Find PDFs"].map(goal=>
        <button type="button" key={goal} disabled={!run} onClick={()=>run?.(goal)}>{goal}</button>)}
    </div>
  </article>;
}

export default function CommandFeed({ events, history, isRunning, isConnected, pendingApproval, loading, onSubmit, onApprove, onPause, onDeny, documents, launcher, closeLauncher, openConnection, openSettings, startModel, starting }: CommandFeedProps) {
  const scroll = useRef<HTMLDivElement>(null);
  const lastOptions = useRef<RunOptions>({});
  function send(goal: string, options: RunOptions) {
    // A numbered clarification continues the same selection, never an old attachment.
    lastOptions.current = {planner:options.planner, provider:options.provider, workspace:options.workspace};
    onSubmit(goal,options);
  }
  const [away, setAway] = useState(false);
  const last = events[events.length - 1];
  const previous = [...events].reverse().find(event=>event.report)?.report ?? history[history.length-1]?.output;
  const previousDocument = !!previous && typeof previous==="object" &&
    (("planner" in previous && previous.planner==="document") ||
     ("general_answer" in previous && previous.general_answer===false) ||
     ("answer" in previous && typeof previous.answer==="string"));
  const task=[...events].reverse().find(event=>event.event==="task_started");
  const [stopping,setStopping]=useState("");
  const [stopError,setStopError]=useState("");
  async function stop() {
    if (!task?.session_id || typeof task.control_id!=="string") return;
    setStopping(task.control_id);setStopError("");
    try {await action("sessions/"+task.session_id+"/manage",{operation:"stop",control_id:task.control_id})}
    catch {setStopError("Check the latest result before trying again.");setStopping("")}
  }
  const welcome = !documents.source && !events.length && !history.length && !isRunning;

  function jump() {
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
    setAway(false);
  }

  useEffect(() => {
    if (!away || pendingApproval || last?.event === "task_started") jump();
  }, [last, history, pendingApproval, isRunning]);

  return (
    <section className={"conversation" + (welcome ? " landing" : "")}>
      {!welcome && <div className="thread scroll" ref={scroll} onScroll={e => {
        const el = e.currentTarget;
        setAway(el.scrollHeight - el.scrollTop - el.clientHeight > 100);
      }}>
        <div className="thread-inner" role="log" aria-label="Conversation">
          {history.length > 0 && <>
            <h2 className="mb-1 text-xs font-medium uppercase tracking-wider text-zinc-400">Session history</h2>

            {history.map(entry => {
              const doc = entry.output && typeof entry.output === "object" ? documentFrom(entry.output as StepReport) : null;
              return <article key={entry.id} className="history-turn">
                <div className="bubble">{entry.goal}</div>
                <AnswerSource report={entry.output}/>
                <p>{entry.summary}</p>
                {doc && <button className="source-link" onClick={()=>documents.open(doc)}><FileText size={16}/>{doc.name}</button>}
                <small>{entry.status === "approval_required" ? "Past preview" : prettyStatus(entry.status)} · {new Date(entry.timestamp).toLocaleString()}</small>
              </article>;
            })}
          </>}
          {documents.source && !events.length && !history.length && <div className="intro-document">
            <FlightMark/><h2>{documents.source.name}</h2><p>Choose a page, then ask about its contents.</p>
          </div>}
          {events.map((event, index) => {
            switch (event.event) {
              case "task_started":
                if (event.progress?.length) return isRunning && event === task
                  ? <PlanProgress key={index} rows={event.progress}/> : null;
                if (events[index-1]?.event === "approval_required") return null;
                return <article key={index} className="bubble">{event.goal}</article>;
              case "step_done":
                return <StepCard key={index} event={event} open={documents.open}/>;
              case "approval_required":
                return pendingApproval === event
                  ? <ApprovalCard key={index} event={event} onPause={()=>onPause(event)} onApprove={(remember) => onApprove(event, remember)} onDeny={() => onDeny(event)} />
                  : null;
              case "approval_denied":
                if (event.progress?.length) return <article key={index} className="outcome">
                  <PlanProgress rows={event.progress}/><p>Stopped. No further steps will run.</p>
                </article>;
                return <p key={index} className="text-sm text-zinc-400">{event.message?.startsWith("Fallback") ? event.message : "Approval declined. The operation was not run."}</p>;
              case "clarification":
                return <article key={`${index}-clarify`} className="notice-card">
                  <h3 className="text-sm font-medium text-zinc-200">More information needed</h3>
                  <p className="mt-2 text-sm text-zinc-400">{event.question || event.message || "Please clarify the request."}</p>
                  {Array.isArray(event.candidates) && event.candidates.length > 0 &&
                    <ol className="choices">{event.candidates.map((candidate, i) =>
                      <li key={i}><button disabled={last !== event || isRunning || loading || !isConnected}
                        onClick={() => onSubmit(String(i + 1), lastOptions.current)}>
                        <span>{i+1}</span>{typeof candidate === "string" ? candidate : JSON.stringify(candidate)}
                      </button></li>)}</ol>}
                </article>;
              case "task_completed":
              case "task_failed": {
                const report = event.report;
                const success = event.event === "task_completed";
                if (report?.status === "unsupported") {
                  return <UnsupportedCard key={`${index}-unsupported`} message={report.message ?? "This request is outside the agent's current supported tools."}
                    run={last===event && isConnected && !loading && !isRunning ? goal=>send(goal,{provider:"ollama"}) : undefined}/>;
                }
                const partial = report?.status === "partially_completed";
                const heading = report?.status==="cancelled"?"Stopped":partial ? "Partially completed" : report?.status === "answered" ? "AutoPilot"
                  : report?.status === "candidate_selected" ? "File selected" : success ? "Task finished" : "Task failed";
                const plannedStderr = report?.plan?.arguments?.stderr;
                const output = report?.tool_result?.output;
                const outputStderr = typeof output === "object" && output !== null && "stderr" in output ? output.stderr : "";
                const isWindowsCmdError = /is not recognized as an internal or external command/i.test(
                  `${typeof plannedStderr === "string" ? plannedStderr : ""}\n${typeof outputStderr === "string" ? outputStderr : ""}`,
                );
                const failureHint = report?.status==="cancelled" || report?.planner==="app_task" || /MCP connections|Ollama|local model/i.test(report?.message ?? "") ? ""
                  : ["search_web", "open_webpage"].includes(report?.plan?.tool_name ?? "")
                    ? "Check your internet connection or try a different public page."
                  : report?.status === "denied"
                  ? "Check that the path is inside an approved folder and that the requested operation is allowed."
                  : isWindowsCmdError
                    ? "This machine uses Windows CMD. Try Windows commands like 'dir' instead of 'ls', or 'type' instead of 'cat'."
                  : /HTTP 403|returned HTTP 403/i.test(report?.message ?? "")
                    ? "Some websites block automated requests. Try a public page such as https://example.com."
                    : "Check that the file or folder exists and is approved. If local planning failed, try the Heuristic planner.";
                return <article key={index} className="outcome">
                  <PlanProgress rows={report?.progress}/>
                  {heading==="AutoPilot" ? <div className="byline"><FlightMark/>AutoPilot</div> :
                    <h3 className={partial ? "partial" : success ? "complete" : "failure"}>{heading}</h3>}
                  {report?.summary && <p>{report.summary}</p>}
                  <AnswerSource report={report}/>
                  {report?.message && <p className="answer">{report.message}</p>}
                  {last === event && report?.connection && <button className="source-link"
                    onClick={()=>openConnection(report.connection!)}>Review connection permissions</button>}
                  {last === event && report?.can_retry && <button className="source-link"
                    disabled={!isConnected || isRunning || loading || !!pendingApproval}
                    onClick={()=>send("retry",lastOptions.current)}>Recheck and review</button>}
                  {last === event && startModel && (!success || partial) && /start ollama|ollama serve/i.test(report?.message ?? "") &&
                    <button className="source-link" disabled={starting} onClick={startModel}>{starting?"Starting…":"Start Ollama"}</button>}
                  {success && event.citation?.id===documents.id && documents.source && (documents.source.file || documents.source.sha256) &&
                    <button className="source-link" onClick={()=>documents.goToPage(event.citation!.page)}>
                      <FileText size={15}/>View source · Page {event.citation.page}
                    </button>}
                  {!success && failureHint && <details><summary>More help</summary><p className="mt-3 text-xs leading-5 text-zinc-400"><span className="font-medium text-zinc-400">Try this:</span> {failureHint}</p></details>}
                  {report?.planner_note && <p className="mt-2 text-xs text-zinc-400">{report.planner_note}</p>}
                </article>;
              }
              case "error":
                return <article role="alert" key={`${index}-error`} className="notice-card">
                  <p>{event.message ?? "An unexpected server error occurred."}</p>
                  {last===event && event.recovery==="ai_settings" &&
                    <button className="source-link" onClick={openSettings}>Open AI settings</button>}
                </article>;
              default:
                return null;
            }
          })}
          {isRunning && <div className="progress" role="status"><LoaderCircle size={15} className="animate-spin"/>
            {stopping && task?.control_id===stopping ? "Stopping after the current operation…" : last?.event==="planning" ? "Planning with "+last.planner+"…" : "Working…"}
            {task && typeof task.control_id==="string" && task.control_id!==stopping &&
              <button className="secondary" onClick={stop}>Stop</button>}
            {stopError && <span>{stopError}</span>}</div>}
        </div>
      </div>}
      {away && <button className="jump" onClick={jump} aria-label="Jump to latest"><ArrowDown size={17}/></button>}
      <InputBar openSettings={openSettings} previousDocument={previousDocument} launcher={launcher} closeLauncher={closeLauncher} documents={documents} welcome={welcome} isRunning={isRunning} loading={loading} approval={!!pendingApproval} isConnected={isConnected} onSubmit={send}/>
    </section>
  );
}
