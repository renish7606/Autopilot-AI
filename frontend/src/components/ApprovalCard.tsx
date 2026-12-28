import { ShieldAlert } from "lucide-react";
import { providerNames } from "./AiModels";
import type { AgentEvent, TaskProgress } from "../lib/types";

export function PlanProgress({ rows }: { rows?: TaskProgress[] }) {
  if (!rows?.length) return null;
  return <ol aria-label="Task steps" aria-live="polite" className="my-3 space-y-2 text-sm">
    {rows.map(({title, status, requires_approval}, i) => {
      const active = status === "waiting" || status === "running";
      const color = status === "completed" ? "text-emerald-400" : status === "failed" ? "text-red-400"
        : active ? "text-amber-400" : "text-zinc-400";
      return <li key={i} aria-current={active ? "step" : undefined} className="flex items-baseline justify-between gap-3">
        <span className={active ? "font-medium" : "text-zinc-400"}>{i+1}. {title}</span>
        <span className={"shrink-0 text-xs " + color}>
          {requires_approval && status === "pending" ? "Needs approval" : status === "waiting" ? "Awaiting approval" : status[0].toUpperCase()+status.slice(1)}
        </span>
      </li>;
    })}
  </ol>;
}

interface ApprovalCardProps {
  event: AgentEvent;
  onApprove: (remember?: boolean) => void;
  onDeny: () => void;
  onPause: () => void;
}

export default function ApprovalCard({ event, onApprove, onDeny, onPause }: ApprovalCardProps) {
  const plan = event.plan;
  const local = event.cloud_provider==="Ollama";
  if (typeof event.cloud_provider === "string") return (
    <article role="region" aria-label={event.fallback?"Review fallback":"Review cloud request"} className="approval">
      {typeof event.fallback==="string" && event.fallback && <p className="fallback-reason">{event.fallback} The first request may still count toward usage.</p>}
      <h3>{local ? "Try local Ollama instead?" : <>Share this text with {event.cloud_provider}?</>}</h3>
      {typeof event.route_reason==="string" && <small>{event.route_reason}</small>}
      <p>{String(event.model)} · {event.message}</p>
      <pre className="my-3 max-h-56 overflow-auto whitespace-pre-wrap break-all text-xs">{String(event.prompt)}</pre>
      <details><summary>Instructions sent with this request</summary><p className="text-xs">{String(event.instructions)}</p></details>
      <div className="row mt-3">
        <button type="button" className="primary" onClick={()=>onApprove(false)}>{local?"Use Ollama once":"Share once"}</button>
        <button type="button" className="secondary" onClick={onDeny}>Deny</button>
      </div>
    </article>
  );
  if (event.paused) return <article className="approval" role="region" aria-label="Paused review">
    <h3>Review paused</h3>
    <PlanProgress rows={event.progress}/>
    <p>{plan?.description} · No approval granted. The original five-minute limit still applies.</p>
    <div className="row"><button className="primary" onClick={onPause}>Resume review</button>
      <button className="secondary" onClick={onDeny}>Cancel task</button></div>
  </article>;
  const actions = Array.isArray(event.planned_actions) ? event.planned_actions : [];
  const args = plan?.arguments;
  const office = !actions.length && /^mcp_(word|excel|powerpoint)_write$/.test(plan?.tool_name ?? "");
  const notepad = plan?.tool_name === "notepad_insert";
  const preview = notepad && args ? String(args.content) : office && args
    ? [args.cell ? "Cell " + args.cell : args.source ? "Append to a copy" : "New file", args.content].join("\n\n")
    : JSON.stringify(actions.length ? actions : args, null, 2);
  return (
    <article role="region" aria-label="Review operation" className="approval">
      <div className="flex items-start gap-3">
        <ShieldAlert size={17} className="mt-0.5 shrink-0 text-amber-500" />
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-medium text-zinc-100">Approval required</h3>
          <PlanProgress rows={event.progress}/>
          {(event.provider==="gemini" || event.provider==="openai") && typeof event.model==="string" &&
            <small>Planned with {providerNames[event.provider]} · {event.model}</small>}
          <p className="mt-2 text-sm text-zinc-300">{plan?.description ?? (actions.length ? `${actions.length} planned action(s) will modify data.` : "This operation will change data.")}</p>
          {plan?.risk_level && <p className="mt-2 text-xs text-amber-500">Risk: {plan.risk_level}</p>}
          {notepad && args && <p className="mt-2 break-all text-xs text-zinc-300">Notepad · {String(args.title)} · PID {String(args.pid)}</p>}
          {!notepad && event.workspace && <p className="mt-2 break-all text-xs text-zinc-300">Workspace · {event.workspace}</p>}
          {event.resolved_source && <p className="mt-2 break-all text-xs text-zinc-300">Source · {event.resolved_source}</p>}
          {event.resolved_path && <p className="mt-2 break-all text-xs text-zinc-300">Target · {event.resolved_path}</p>}
          <pre className="mt-3 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded bg-zinc-950 p-3 text-xs text-zinc-200">{preview}</pre>
          {event.message && <p className="mt-2 text-xs leading-5 text-zinc-400">{event.message}</p>}
          {Array.isArray(event.remaining) && event.remaining.length>0 && <p>Next · {event.remaining.join(" → ")}</p>}
          <div className="mt-4 flex flex-wrap gap-2">
            <button type="button" onClick={onPause} className="secondary">Pause</button>
            <button type="button" onClick={() => onApprove(false)} className="primary">Allow once</button>
            {event.can_remember_app && <button type="button" onClick={() => onApprove(true)} className="rounded-md border border-zinc-600 px-3 py-1.5 text-xs text-zinc-100 hover:bg-zinc-800">Always allow this app</button>}
            <button type="button" onClick={onDeny} className="rounded-md border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800">Deny</button>
          </div>
          <p className="mt-3 text-[11px] text-zinc-400">Allow once covers only the operation shown above.</p>
        </div>
      </div>
    </article>
  );
}
