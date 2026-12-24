import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, FileText, X } from "lucide-react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import type { Source } from "../lib/documents";

interface Props {
  source: Source;
  page: number;
  goToPage: (value: number) => void;
  onText: (value: string) => void;
  close: () => void;
}

async function pdfBytes(source: Source, signal: AbortSignal) {
  if (source.file) return source.file.arrayBuffer();
  const response = await fetch("/api/preview/pdf", {
    method: "POST", signal, headers: { "Content-Type": "application/json", "X-AutoPilot-Preview": "1" },
    body: JSON.stringify({ path: source.path, sha256: source.sha256 }),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail || "Preview unavailable. Read the document again.");
  }
  return response.arrayBuffer();
}

export default function DocumentPane({source, page, goToPage, onText, close}: Props) {
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [error, setError] = useState("");
  const [text, setText] = useState(source.text);
  const [readMode, setReadMode] = useState(false);
  const [term, setTerm] = useState("");
  const canvas = useRef<HTMLCanvasElement>(null);
  const isPdf = !!(source.sha256 || source.file);

  useEffect(() => {
    if (!isPdf) return;
    const controller = new AbortController();
    const {signal} = controller;
    let task: ReturnType<typeof import("pdfjs-dist").getDocument> | undefined;
    async function load() {
      const [module, data] = await Promise.all([import("pdfjs-dist"), pdfBytes(source, signal)]);
      if (signal.aborted) return;
      module.GlobalWorkerOptions.workerSrc = workerUrl;
      task = module.getDocument({data, isEvalSupported: false});
      task.onPassword = () => { setError("Password-protected PDFs cannot be previewed."); void task?.destroy(); };
      const doc = await task.promise;
      if (!signal.aborted) setPdf(doc);
    }
    load().catch(e => { if (!signal.aborted) setError(e.message || "Could not open the PDF."); });
    return () => { controller.abort(); void task?.destroy(); };
  }, [source, isPdf]);

  useEffect(() => {
    if (!pdf) return;
    let disposed = false;
    let cancel: (() => void) | undefined;
    const node = canvas.current!;
    node.parentElement?.scrollTo(0,0);
    const context = node.getContext("2d")!;
    context.clearRect(0,0,node.width,node.height);
    setText("");
    onText("");
    async function render(doc: PDFDocumentProxy) {
      const current = await doc.getPage(page);
      if (disposed) return;
      const view = current.getViewport({scale: 1});
      const viewport = current.getViewport({scale: Math.min(2.3, 1650 / Math.max(view.width,view.height))});
      node.width = viewport.width;
      node.height = viewport.height;
      const job = current.render({canvas:node, viewport});
      cancel = () => job.cancel();
      const [, content] = await Promise.all([job.promise,current.getTextContent()]);
      if (disposed) return;
      const value = content.items.map(item => "str" in item ? item.str + (item.hasEOL ? "\n" : " ") : "").join("").trim().slice(0,100000);
      setText(value);
      onText(value ? ("Page "+page+"\n"+value).slice(0,6000) : "");
    }
    render(pdf).catch(() => { if (!disposed) setError("Could not display this page."); });
    return () => { disposed = true; cancel?.(); };
  }, [pdf, page, onText]);

  const plain = !isPdf || !!error || readMode;
  const pattern = term.trim().replace(/[.*+?^$()|[\]\\]/g, "\\$&");
  const parts = pattern ? text.split(new RegExp("("+pattern+")","ig")) : [text];
  return <aside className="document">
    <div className="panel-title"><FileText size={17}/><strong className="truncate" title={source.path}>{source.name}</strong>
      <button className="icon-button" aria-label="Close preview" onClick={close}><X size={18}/></button>
    </div>
    {isPdf && !error && <div className="page-tools">
      <button className="icon-button" aria-label="Previous page" disabled={!pdf || page<=1} onClick={()=>goToPage(page-1)}><ChevronLeft size={16}/></button>
      <span>{pdf ? "Page "+page+" of "+pdf.numPages : "Opening PDF…"}</span>
      <button className="icon-button" aria-label="Next page" disabled={!pdf || page>=pdf.numPages} onClick={()=>goToPage(page+1)}><ChevronRight size={16}/></button>
      <button className="secondary" onClick={()=>setReadMode(!readMode)}>{readMode?"Original":"Text"}</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {plain && !!text && <input className="search-text" type="search" placeholder="Find and highlight text" aria-label="Find in preview" value={term} maxLength={100} onChange={e=>setTerm(e.target.value)}/>}
    <div className="scroll page-body">
      <canvas ref={canvas} hidden={plain} aria-label={"PDF page "+page}/>
      {plain && <pre>{text ? parts.map((part,i)=>i%2?<mark key={i}>{part}</mark>:part) : "No readable text available."}</pre>}
    </div>
    {pdf && !text && <small>No text extracted yet. Scanned pages may need OCR.</small>}
    {source.truncated && !pdf && <small>Showing a partial text preview.</small>}
    <small>{isPdf ? "Ask about the selected page" : "Extracted text"} · Up to 6,000 characters</small>
  </aside>;
}
