import { Check, ChevronDown, ChevronRight, CircleX, FileText, Wrench } from "lucide-react";
import { useState } from "react";
import type { AgentEvent } from "../lib/types";

import { documentFrom, type Source } from "../lib/documents";

interface StepCardProps { event: AgentEvent; open: (doc:Source)=>void }

export default function StepCard({ event, open }: StepCardProps) {
  const [expanded, setExpanded] = useState(false);
  const doc = documentFrom(event);
  const verified = event.verification?.passed === true;
  const failed = event.verification?.passed === false || event.tool_result?.status === "error" || event.tool_result?.status === "denied";
  const statusLabel = verified ? (event.plan?.tool_name==="search_web" ? "Search complete" : "Verified")
    : failed ? "Failed" : "Unverified";
  const output = event.tool_result?.output;
  const data = verified && output && typeof output === "object" ? output : {};
  const choices: string[] = "matches" in data && Array.isArray(data.matches)
    ? data.matches.filter((item) => typeof item === "string")
    : "results" in data && Array.isArray(data.results)
      ? data.results.map((row) => row?.file_path).filter((path) => typeof path === "string") : [];
  const mcp = event.plan?.tool_name?.startsWith("mcp_");
  const content = "content" in data && typeof data.content === "string" ? data.content : "";

  const items = "items" in data && Array.isArray(data.items) ? data.items : null;
  const stdout = "stdout" in data && typeof data.stdout === "string" ? data.stdout : "";
  const file = event.plan?.tool_name === "read_file_contents" && "path" in data && typeof data.path === "string" ? data.path : "";
  const title = file ? file.split(/[\\/]/).pop() : event.plan?.description || event.plan?.tool_name?.replace(/_/g, " ") || "Task";
  const detail = !verified && output && typeof output === "object" && "detail" in output && typeof output.detail === "string" ? output.detail : "";

  if (doc?.sha256) return <article className="file-read">
    <button className="source-link" onClick={()=>open(doc)}>
      <FileText size={17}/><span>{doc.name}</span><ChevronRight size={15}/>
    </button>
    <small><Check size={13}/>Read and verified</small>
  </article>;

  return (
    <article className="step-card">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          {file ? <FileText size={17} className="text-blue-300"/> : <Wrench size={16} className="text-blue-300"/>}
          <strong className="text-sm font-medium" title={file || event.plan?.tool_name}>{title}</strong>
          {typeof event.attempts === "number" && event.attempts > 1 && <span className="text-[11px] text-zinc-400">{event.attempts} attempts</span>}
        </div>
        <span className={`inline-flex items-center gap-1.5 text-xs ${verified ? "text-green-500" : failed ? "text-red-400" : "text-zinc-400"}`}>
          {verified ? <Check size={13} /> : failed ? <CircleX size={13} /> : <span className="h-2 w-2 rounded-full bg-zinc-600" />}
          {statusLabel}
        </span>
      </div>
      {detail && <p className="mt-3 text-sm text-red-300">{detail}</p>}
      {!file && event.verification?.summary && <p className="mt-2 text-xs leading-5 text-zinc-400">{event.verification.summary}</p>}
      {event.report?.planner_note && <p className="mt-2 text-[11px] italic text-zinc-400">{event.report.planner_note}</p>}
      {mcp && verified && <div className="mcp-result">
        {"path" in data && <p>{String(data.path)}</p>}
        {"state" in data && "title" in data && <p>{String(data.title)} · {String(data.state)}</p>}
        {"repository" in data && <p>{String(data.repository)}</p>}
        {"url" in data && "title" in data && <p>{String(data.title)} · {String(data.url)}</p>}
        {"links" in data && Array.isArray(data.links) ? data.links.length
          ? <ol>{data.links.map((link, index) => <li key={index}>{link.title} · {link.url}</li>)}</ol>
          : <p>No links found.</p>
          : "matched" in data ? <p>Text preview verified. The tab closed without submitting the form.</p>
          : "text" in data && <pre>{String(data.text)}</pre>}
        {"truncated" in data && data.truncated === true && <p>Showing a shortened result.</p>}
      </div>}
      {event.plan?.tool_name === "search_web" && "results" in data && Array.isArray(data.results) &&
        <div className="mcp-result">{data.results.length ? data.results.map(row =>
          <div key={row.url} className="mb-3">
            <a href={row.url} target="_blank" rel="noopener noreferrer" className="text-blue-300 underline">{row.rank}. {row.title}</a>
            <p>{row.snippet}</p>
          </div>) : "No web results found."}</div>}
      {event.plan?.tool_name === "open_webpage" && "url" in data && "text" in data &&
        <div className="mcp-result"><a className="text-blue-300 underline" href={String(data.url)} target="_blank" rel="noopener noreferrer">{String(data.url)}</a>
          <pre className="whitespace-pre-wrap">{String(data.text)}</pre></div>}
      {items && <>
        <p className="mt-3 text-sm">{items.length} {items.length === 1 ? "item" : "items"}</p>
        <ul className="files">{items.slice(0,100).map((entry, index) => <li key={index}>
          <span>{entry.name}</span><small>{entry.type}</small></li>)}</ul>
        {items.length > 100 && <p className="text-xs">Showing the first 100. Expand tool output for the rest.</p>}
      </>}
      {stdout && <pre className="files">{stdout}</pre>}
      {"matches" in data && !choices.length && <p className="mt-3 text-sm">No matching files found.</p>}
      {choices.length > 0 && <>
        <ol className="mt-3 max-h-48 list-inside list-decimal space-y-1 overflow-auto break-all text-xs text-zinc-300">
          {choices.map((path) => <li key={path}>{path}</li>)}
        </ol>
        <p className="mt-2 text-xs text-zinc-400">{choices.length > 1 ? "Try “Read the second one”." : "Try “Read it” or “Summarize it”."}</p>
      </>}
      {doc && <button className="source-link" onClick={()=>open(doc)}><FileText size={16}/>{doc.name} · Preview</button>}
      {file && !doc && <pre className="mt-3 max-h-56 overflow-auto whitespace-pre-wrap break-words text-sm leading-6 text-zinc-200">{content || "This file contains no readable text."}</pre>}
      {"truncated" in data && data.truncated === true && <p className="mt-2 text-xs text-amber-300">Only part of the result was returned.</p>}
      {output !== undefined && (
        <div className="mt-3 border-t border-zinc-800 pt-2">
          <button type="button" onClick={() => setExpanded((value) => !value)} className="flex items-center gap-1 text-xs text-zinc-400 hover:text-zinc-200" aria-expanded={expanded}>
            {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Tool output
          </button>
          {expanded && file && <p className="mt-2 text-xs text-zinc-400">{event.verification?.summary}</p>}
          {expanded && <pre className="mt-2 max-h-64 overflow-auto rounded bg-zinc-950 p-3 font-mono text-[11px] leading-5 text-zinc-400">{JSON.stringify(output, null, 2)}</pre>}
        </div>
      )}
    </article>
  );
}
