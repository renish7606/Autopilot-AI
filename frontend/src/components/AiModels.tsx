import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../hooks/useDashboard";

const names = {gemini: "Gemini", openai: "OpenAI"};
type Cloud = keyof typeof names;
export type Provider = Cloud | "ollama" | "auto";
export const providerNames = {...names, ollama:"Ollama"};
type Profile = {id: Cloud; configured: boolean; model: string};
const ids: Cloud[] = ["gemini","openai"];
const preference = "autopilot.answer-provider";

type Route = keyof typeof providerNames;
type Preferences = {
  questions: Route; planning: Route; privacy: "review" | "no_context" | "local";
  fallback: "ask" | "off"; tracking: boolean; revision: number;
};
type Usage = {
  provider: Route; model: string; requests: number; failures: number; measured: number;
  inputs: number|null; outputs: number|null; tokens: number|null; average_ms: number;
};

function post<T>(path: string, data: object = {}) {
  return api<T>("ai/" + path, {
    method: "POST", headers: {"X-AutoPilot-AI": "1", "Content-Type": "application/json"},
    cache: "no-store", redirect: "error", body: JSON.stringify(data)
  });
}

function request<T>(id: Cloud, operation: string, data: object = {}) {
  return post<T>(id+"/"+operation,data);
}

export function autoProvider(route: Route, profiles: Partial<Record<Cloud, Profile>>): Route {
  if (route==="ollama" || profiles[route]?.configured) return route;
  const other = route==="gemini" ? "openai" : "gemini";
  return profiles[other]?.configured ? other : "ollama";
}

const Models = createContext<{
  profiles: Partial<Record<Cloud,Profile>>;
  current: Provider;
  localModel?: string;
  policy: Preferences|null;
  save: (patch: Partial<Preferences>) => Promise<void>;
  refresh: () => void;
  choose: (id: Provider) => void;
  update: (profile: Profile) => void;
} | null>(null);

export function ModelSettings({children,localModel}: {children: ReactNode; localModel?: string}) {
  const [profiles, setProfiles] = useState<Partial<Record<Cloud, Profile>>>({});
  const [policy,setPolicy] = useState<Preferences|null>(null);
  const revision = useRef({gemini:0,openai:0});
  const refreshing = useRef(false);
  const refresh = useCallback(()=>{
    if (refreshing.current) return;
    refreshing.current=true;
    const before={...revision.current};
    post<{profiles:Partial<Record<Cloud,Profile>>;preferences:Preferences}>("overview").then(data=>{
      setPolicy(old=>old && old.revision>data.preferences.revision ? old : data.preferences);
      setProfiles(old=>{
        const next={...old};
        for (const id of ids) if (before[id]===revision.current[id]) next[id]=data.profiles[id];
        return next;
      });
    }).catch(()=>setPolicy(null)).finally(()=>{refreshing.current=false});
  },[]);
  async function save(patch: Partial<Preferences>) {
    if (!policy) throw new Error("Reload AI settings.");
    const saved = await post<Preferences>("preferences",{...policy,...patch});
    setPolicy(old=>old && old.revision>saved.revision ? old : saved);
  }
  useEffect(()=>{
    refresh();
    window.addEventListener("focus",refresh);
    return ()=>window.removeEventListener("focus",refresh);
  },[refresh]);
  const [current, setCurrent] = useState<Provider>(() => {
    const saved = localStorage.getItem(preference);
    return saved === "openai" || saved === "gemini" || saved === "ollama" ? saved : "auto";
  });
  function choose(id: Provider) {
    setCurrent(id);
    localStorage.setItem(preference, id);
  }
  function update(profile: Profile) {
    revision.current[profile.id]++;
    setProfiles(previous=>({...previous,[profile.id]:profile}));
  }
  return <Models.Provider value={{profiles,current,localModel,choose,update,policy,save,refresh}}>{children}</Models.Provider>;
}

export function useModels() {
  const state = useContext(Models);
  if (!state) throw new Error("Model settings missing");
  return state;
}

export function ProviderOptions({selected}: {selected?: Provider}) {
  const {profiles,current} = useModels();
  return <>{ids.filter(id=>profiles[id]?.configured || id===current || id===selected).map(id=>
    <option key={id} value={id}>{names[id]}{profiles[id]?.configured===false?" · Disconnected":""}</option>)}</>;
}

function Connection({id}: {id: Cloud}) {
  const {profiles,update,policy} = useModels();
  const locked = !policy || policy.privacy==="local";
  const profile = profiles[id];
  const name = names[id];
  const field = useRef<HTMLInputElement>(null);
  const [models,setModels] = useState<string[]>([]);
  const [model,setModel] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [note,setNote] = useState("");
  const [remove,setRemove] = useState(false);
  function reset() {
    setModels([]);setModel("");setNote("");setError("");setRemove(false);
  }
  async function run(operation: "test" | "save" | "remove") {
    if (!field.current || busy) return;
    setBusy(true);setError("");setNote("");
    const key = field.current.value.trim();
    try {
      if (operation === "test") {
        setModels([]);
        const result = await request<{models:string[]}>(id,operation,key ? {key} : {});
        setModels(result.models);
        setModel(result.models.find(item=>item === profile?.model) || result.models[0]);
        setNote("Model list verified. Choose a model and save to use it.");
      } else {
        const result = await request<Profile>(id,operation,operation==="remove" ? {} : {model,...(key?{key}:{})});
        update(result);
        if (field.current) field.current.value="";
        reset();
        setNote(operation==="remove"?"Key removed from this PC.":"Saved in Windows Credential Manager.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Connection failed.");
    } finally {setBusy(false)}
  }
  return <details className="ai-connection" onToggle={e=>{
    if (!e.currentTarget.open && !busy && field.current) {field.current.value="";reset()}
  }}>
    <summary>{name} <span>{profile?.model || (profile ? "Connect" : "Check connection")}</span></summary>
    <input ref={field} type="password" aria-label={name+" API key"} autoComplete="off" spellCheck={false}
      maxLength={512} disabled={busy || locked} onInput={reset}
      placeholder={profile?.configured?"Key saved · Enter a replacement or leave blank":"Paste "+name+" API key"}/>
    {!!models.length && <select aria-label={name+" model"} disabled={busy} value={model}
      onChange={e=>setModel(e.target.value)}>{models.map(item=><option key={item}>{item}</option>)}</select>}
    <div className="row">
      <button className="secondary" disabled={busy || locked} onClick={()=>run("test")}>Test connection</button>
      {!!models.length && <button className="primary" disabled={busy || locked} onClick={()=>run("save")}>Save model</button>}
      {profile?.configured && <button className="secondary" disabled={busy}
        onClick={()=>remove?run("remove"):setRemove(true)}>{remove?"Confirm removal":"Remove key"}</button>}
    </div>
    {(busy||note) && <p role="status">{busy?"Checking settings…":note}</p>}
    {error && <p role="alert">{error}</p>}
  </details>;
}

function UsagePanel() {
  const [days,setDays] = useState(30);
  const [rows,setRows] = useState<Usage[]|null>(null);
  const [confirm,setConfirm] = useState(false);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  async function load(period:number,clear=false) {
    setBusy(true);setConfirm(false);setDays(period);setError("");setRows(null);
    try {
      if(clear) await post("reset-usage",{confirm:true});
      const usage = await post<{models:Usage[]}>("usage",{days:period});
      setRows(usage.models);
    } catch { setError("Could not load local usage. Try refreshing."); }
    finally {setBusy(false)}
  }
  return <details className="ai-connection" onToggle={e=>{
    if (e.currentTarget.open) void load(days);
    else setConfirm(false);
  }}>
    <summary>Model usage <span>On this PC</span></summary>
    <div className="row">
      <select aria-label="Usage period" disabled={busy} value={days} onChange={e=>load(Number(e.target.value))}>
        <option value={1}>Today</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option>
      </select>
      <button className="secondary" disabled={busy} onClick={()=>load(days)}>Refresh usage</button>
    </div>
    {busy && <p role="status">Loading usage…</p>}
    {error && <p role="alert">{error}</p>}
    {rows?.length===0 && <p>No model requests recorded in this period.</p>}
    {rows?.map(row=><div className="model-usage" key={row.provider+":"+row.model}>
      <strong>{providerNames[row.provider]} · {row.model}</strong>
      <p>{row.requests} {row.requests===1?"request":"requests"} · {row.failures} failed · {(row.average_ms/1000).toFixed(2)}s average</p>
      <p>{row.tokens===null ? "Token counts unavailable" : <>{row.tokens.toLocaleString()} tokens · {row.inputs?.toLocaleString() ?? "–"} in · {row.outputs?.toLocaleString() ?? "–"} out</>}</p>
      {row.measured>0 && row.measured<row.requests && <p>Counts available for {row.measured} of {row.requests} requests.</p>}
    </div>)}
    <p>UTC days · Dashboard AI requests only. Totals may include reasoning tokens. Check provider billing for charges.</p>
    <div className="row">
      <button className="secondary" disabled={busy} onClick={()=>confirm?load(days,true):setConfirm(true)}>
        {confirm?"Confirm clear all usage":"Clear usage"}
      </button>
      {confirm && <button className="secondary" onClick={()=>setConfirm(false)}>Cancel</button>}
    </div>
  </details>;
}

function Routing() {
  const {policy,save,refresh,profiles} = useModels();
  const [pending,setPending] = useState<Partial<Preferences>|null>(null);
  const busy = pending !== null;
  const [error,setError] = useState("");
  async function change(patch:Partial<Preferences>) {
    setPending(patch);setError("");
    try { await save(patch); }
    catch (e) {setError(e instanceof Error ? e.message : "Could not save changes.");refresh()}
    finally {setPending(null)}
  }
  if (!policy) return <button className="secondary" onClick={refresh}>Reload AI settings</button>;
  const local = policy.privacy==="local";
  return <>
    <label className="setting">AI privacy
      <select aria-label="AI privacy" disabled={busy} value={policy.privacy}
        onChange={e=>change({privacy:e.target.value as Preferences["privacy"]})}>
        <option value="review">Review every request</option>
        <option value="no_context">Keep context local</option>
        <option value="local">Local AI only</option>
      </select>
    </label>
    <p>{local ? "Cloud AI requests and key tests are blocked. Web searches and connected tools keep their own permissions."
      : policy.privacy==="no_context" ? "Only new questions and app commands can go to the cloud. Documents, tool text and previous answers stay local."
      : "Auto keeps documents local. Select a cloud model explicitly to share an excerpt after review."}</p>
    {!local && <details className="ai-connection">
      <summary>Auto routing <span>Questions &amp; app plans</span></summary>
      {(["questions","planning"] as const).map(key=><label key={key} className="setting">
        {key==="questions"?"General questions":"App planning"}
        <select aria-label={key==="questions"?"Auto questions":"Auto app planning"} value={policy[key]}
          disabled={busy} onChange={e=>change({[key]:e.target.value})}>
          {ids.map(id=><option key={id} value={id}>{names[id]} first</option>)}
          <option value="ollama">{key==="questions"?"Local · Ollama":"Local shortcuts"}</option>
        </select>
      </label>)}
      <p>Auto uses the first connected model, then local. Current choices are {providerNames[autoProvider(policy.questions,profiles)]} for questions and {autoProvider(policy.planning,profiles)==="ollama"?"local shortcuts":providerNames[autoProvider(policy.planning,profiles)]} for app plans.</p>
      <label className="setting">If unavailable
        <select aria-label="Auto fallback" value={policy.fallback} disabled={busy}
          onChange={e=>change({fallback:e.target.value as Preferences["fallback"]})}>
          <option value="ask">Ask before switching</option><option value="off">Stop</option>
        </select>
      </label>
      <p>After a temporary failure, Auto can offer one other connected model or Ollama for questions. Manual selections stay fixed.</p>
    </details>}
    <label className="setting">Track usage locally
      <input aria-label="Track usage locally" type="checkbox" checked={pending?.tracking ?? policy.tracking} disabled={busy}
        onChange={e=>change({tracking:e.target.checked})}/>
    </label>
    <p role="status">{busy ? "Saving AI settings…" : policy.tracking
      ? "Daily counts and timings are stored by model. Chat history is separate."
      : "Usage tracking is paused. Existing counts remain until cleared or expired."}</p>
    {error && <p role="alert">{error}</p>}
    <UsagePanel/>
  </>;
}

export default function AiModels() {
  const {current,choose,policy,refresh} = useModels();
  useEffect(()=>refresh(),[refresh]);
  const locked = policy?.privacy==="local";
  return <section className="ai-models">
    <h3>AI models</h3>
    <p>Keys stay in Windows Credential Manager. Testing lists models without sending a prompt. Cloud answers require your approval and may incur charges.</p>
    {ids.map(id=><Connection key={id} id={id}/>)}
    <label className="setting">Default for answers
      <select aria-label="Default answer provider" disabled={locked} value={locked?"ollama":current} onChange={e=>choose(e.target.value as Provider)}>
        <option value="auto">Auto</option><option value="ollama">Ollama · Local</option><ProviderOptions/>
      </select>
    </label>
    <Routing/>
  </section>;
}
