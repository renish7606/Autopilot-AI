import { ShieldAlert } from "lucide-react";
import type { AgentEvent } from "../lib/types";

interface ApprovalCardProps {
  event: AgentEvent;
  onApprove: (remember?: boolean) => void;
  onDeny: () => void;
}

export default function ApprovalCard({ event, onApprove, onDeny }: ApprovalCardProps) {
  const plan = event.plan;
  const actions = Array.isArray(event.planned_actions) ? event.planned_actions : [];
  const args = plan?.arguments;
  const office = !actions.length && /^mcp_(word|excel|powerpoint)_write$/.test(plan?.tool_name ?? "");
  const preview = office && args
    ? [args.cell ? "Cell " + args.cell : args.source ? "Append to a copy" : "New file", args.content].join("\n\n")
    : JSON.stringify(actions.length ? actions : args, null, 2);
  return (
    <article role="region" aria-label="Review operation" className="rounded-xl border border-amber-500/40 border-l-2 border-l-amber-500 bg-[#1c1b1c] p-4">
      <div className="flex items-start gap-3">
        <ShieldAlert size={17} className="mt-0.5 shrink-0 text-amber-500" />
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-medium text-zinc-100">Approval required</h3>
          <p className="mt-2 text-sm text-zinc-300">{plan?.description ?? (actions.length ? `${actions.length} planned action(s) will modify data.` : "This operation will change data.")}</p>
          {plan?.risk_level && <p className="mt-2 text-xs text-amber-500">Risk: {plan.risk_level}</p>}
          {event.workspace && <p className="mt-2 break-all text-xs text-zinc-300">Workspace · {event.workspace}</p>}
          {event.resolved_source && <p className="mt-2 break-all text-xs text-zinc-300">Source · {event.resolved_source}</p>}
          {event.resolved_path && <p className="mt-2 break-all text-xs text-zinc-300">Target · {event.resolved_path}</p>}
          <pre className="mt-3 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded bg-zinc-950 p-3 text-xs text-zinc-200">{preview}</pre>
          {event.message && <p className="mt-2 text-xs leading-5 text-zinc-400">{event.message}</p>}
          <div className="mt-4 flex flex-wrap gap-2">
            <button type="button" onClick={() => onApprove(false)} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-500">Allow once</button>
            {event.can_remember_app && <button type="button" onClick={() => onApprove(true)} className="rounded-md border border-zinc-600 px-3 py-1.5 text-xs text-zinc-100 hover:bg-zinc-800">Always allow this app</button>}
            <button type="button" onClick={onDeny} className="rounded-md border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800">Deny</button>
          </div>
          <p className="mt-3 text-[11px] text-zinc-400">Allow once covers only the operation shown above.</p>
        </div>
      </div>
    </article>
  );
}
