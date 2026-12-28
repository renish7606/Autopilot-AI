import { useEffect, useState } from "react";
import type { ModelStatus } from "../components/StatusBar";

export async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/" + url, init);
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    throw new Error(detail?.detail || "Request failed (" + response.status + ").");
  }
  return response.json();
}


export function action<T>(url:string,data:object) {
  return api<T>(url,{method:"POST",headers:{"Content-Type":"application/json","X-AutoPilot-Action":"1"},
    body:JSON.stringify(data),redirect:"error",cache:"no-store"});
}

export function useDashboard() {
  const [status, setStatus] = useState<ModelStatus | null>(null);
  const [revision, setRevision] = useState(0);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");
  async function startModel() {
    setStarting(true);
    setStartError("");
    try {
      setStatus(await api<ModelStatus>("ollama/start", { method: "POST", headers: { "X-AutoPilot-Start": "1" } }));
    } catch (error) {
      setStartError(error instanceof Error ? error.message : "Could not start Ollama.");
    } finally { setStarting(false); }
  }

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    let pending=false;
    const load = () => {
      if (document.hidden || pending) return;
      pending=true;
      api<ModelStatus>("status",{signal}).then(setStatus)
        .catch(()=>{if (!signal.aborted) setStatus(null)}).finally(()=>{pending=false});
    };
    load();
    const timer = window.setInterval(load, 30000);
    document.addEventListener("visibilitychange", load);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", load);
    };
  }, [revision]);


  return { status, starting, startModel, startError, refresh: () => setRevision(v => v+1) };
}
