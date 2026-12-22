import { useEffect, useRef, useState } from "react";
import { ArrowDown, LoaderCircle, UserRound } from "lucide-react";
import type { AgentEvent, HistoryEntry, RunOptions, ApprovalHandler } from "../lib/types";
import ApprovalCard from "./ApprovalCard";
import InputBar from "./InputBar";
import StepCard from "./StepCard";

interface CommandFeedProps {
  events: AgentEvent[];
  history: HistoryEntry[];
  loading: boolean;
  isRunning: boolean;
  isConnected: boolean;
  pendingApproval: AgentEvent | null;
  onSubmit: (goal: string, options: RunOptions) => void;
  onApprove: ApprovalHandler;
  onDeny: ApprovalHandler;
}

function prettyStatus(status: string): string {
  return status.replace(/_/g, " ").replace(/^./, (character: string) => character.toUpperCase());
}

function UnsupportedCard({ message }: { message: string }) {
  return <article className="rounded-lg border border-[#272e3a] bg-[#141923] p-4">
    <h3 className="text-sm font-medium text-zinc-200">Not supported yet</h3>
    <p className="mt-2 text-sm leading-6 text-zinc-400">{message}</p>
    <p className="mt-3 text-xs font-medium text-zinc-400">Try a supported request:</p>
    <ul className="mt-2 list-inside list-disc space-y-1 text-xs leading-5 text-zinc-400">
      <li>Show files or search filenames in the approved workspace</li>
      <li>Search the web or read a public webpage</li>
      <li>Inspect the active desktop window</li>
    </ul>
  </article>;
}

export default function CommandFeed({ events, history, isRunning, isConnected, pendingApproval, loading, onSubmit, onApprove, onDeny }: CommandFeedProps) {
  const scroll = useRef<HTMLDivElement>(null);
  const [away, setAway] = useState(false);
  const last = events[events.length - 1];
  const welcome = !events.length && !history.length && !isRunning;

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
            {history.map((entry) => <article key={entry.id} className="rounded-lg border border-[#272e3a] bg-[#141923] p-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0"><p className="text-sm text-zinc-200">{entry.goal}</p><p className="mt-2 text-xs text-zinc-400">{entry.summary}</p></div>
                <span className={`shrink-0 rounded border border-zinc-700 px-2 py-0.5 text-[10px] ${entry.status === "success" || entry.status === "completed" ? "text-green-500" : entry.status === "error" || entry.status === "failed" ? "text-red-400" : "text-zinc-400"}`}>{prettyStatus(entry.status)}</span>
              </div>
              <p className="mt-3 font-mono text-[10px] text-zinc-400">{entry.tool_name} · {new Date(entry.timestamp).toLocaleString()}</p>
            </article>)}
          </>}

          {events.map((event, index) => {
            switch (event.event) {
              case "task_started":
                if (events[index-1]?.event === "approval_required") return null;
                return <article key={`${index}-goal`} className="ml-auto max-w-[85%] rounded-2xl rounded-br-sm border border-[#2a4273] bg-[#17294b] px-4 py-3">
                  <span className="mb-2 flex items-center gap-1.5 text-[11px] text-zinc-400"><UserRound size={12} /> You</span>
                  <p className="whitespace-pre-wrap text-sm leading-6 text-zinc-200">{event.goal}</p>
                </article>;
              case "step_done":
                return <StepCard key={`${index}-step`} event={event} />;
              case "approval_required":
                return pendingApproval === event
                  ? <ApprovalCard key={index} event={event} onApprove={(remember) => onApprove(event, remember)} onDeny={() => onDeny(event)} />
                  : <p key={index} className="text-xs text-zinc-400">{event.plan?.description ?? "Operation submitted for review."}</p>;
              case "approval_denied":
                return <p key={index} className="text-sm text-zinc-400">Approval declined. The operation was not run.</p>;
              case "clarification":
                return <article key={`${index}-clarify`} className="rounded-lg border border-[#272e3a] bg-[#141923] p-4">
                  <h3 className="text-sm font-medium text-zinc-200">More information needed</h3>
                  <p className="mt-2 text-sm text-zinc-400">{event.question || event.message || "Please clarify the request."}</p>
                  {Array.isArray(event.candidates) && event.candidates.length > 0 &&
                    <ol className="choices">{event.candidates.map((candidate, i) =>
                      <li key={i}><button disabled={last !== event || isRunning || loading || !isConnected}
                        onClick={() => onSubmit(String(i + 1), { planner: "auto" })}>
                        <span>{i+1}</span>{typeof candidate === "string" ? candidate : JSON.stringify(candidate)}
                      </button></li>)}</ol>}
                </article>;
              case "task_completed":
              case "task_failed": {
                const report = event.report;
                const success = event.event === "task_completed";
                if (report?.status === "unsupported") {
                  return <UnsupportedCard key={`${index}-unsupported`} message={report.message ?? "This request is outside the agent's current supported tools."} />;
                }
                const partial = report?.status === "partially_completed";
                const heading = partial ? "Partially completed" : report?.status === "answered" ? "AutoPilot"
                  : report?.status === "candidate_selected" ? "File selected" : success ? "Task finished" : "Task failed";
                const plannedStderr = report?.plan?.arguments?.stderr;
                const output = report?.tool_result?.output;
                const outputStderr = typeof output === "object" && output !== null && "stderr" in output ? output.stderr : "";
                const isWindowsCmdError = /is not recognized as an internal or external command/i.test(
                  `${typeof plannedStderr === "string" ? plannedStderr : ""}\n${typeof outputStderr === "string" ? outputStderr : ""}`,
                );
                const failureHint = /MCP connections|Ollama|local model/i.test(report?.message ?? "") ? ""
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
                  <div className="flex items-center gap-2"><span className={`h-2 w-2 rounded-full ${partial ? "bg-amber-500" : success ? "bg-green-500" : "bg-red-500"}`} /><h3 className="text-sm font-medium text-zinc-200">{heading}</h3></div>
                  {report?.summary && <p className="mt-2 text-sm leading-6 text-zinc-400">{report.summary}</p>}
                  {report?.message && <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-6 text-zinc-300">{report.message}</p>}

                  {!success && failureHint && <p className="mt-3 text-xs leading-5 text-zinc-400"><span className="font-medium text-zinc-400">Try this:</span> {failureHint}</p>}
                  {report?.planner_note && <p className="mt-2 text-xs text-zinc-400">{report.planner_note}</p>}
                </article>;
              }
              case "error":
                return <article role="alert" key={`${index}-error`} className="rounded-lg border border-red-900/60 bg-[#141923] p-4 text-sm text-red-300">{event.message ?? "An unexpected server error occurred."}</article>;
              default:
                return null;
            }
          })}
          {isRunning && <div className="progress" role="status"><LoaderCircle size={15} className="animate-spin"/>
            {last?.event === "planning" ? "Planning with " + last.planner + "…" : "Working…"}</div>}
        </div>
      </div>}
      {away && <button className="jump" onClick={jump} aria-label="Jump to latest"><ArrowDown size={17}/></button>}
      <InputBar welcome={welcome} isRunning={isRunning} loading={loading} approval={!!pendingApproval} isConnected={isConnected} onSubmit={onSubmit}/>
    </section>
  );
}
