import { useEffect, useState } from "react";
import { CircleCheck, CircleAlert, Play, Repeat2 } from "lucide-react";
import { action, api } from "../hooks/useDashboard";
import type { RunOptions } from "../lib/types";

type Recipe = {title:string; fields:Record<string,string>; steps:string[]};
type Saved = Recipe & {id:string; name:string};
type Library = {saved:Saved[]; available:(Recipe & {source:number})[]};
export type RunRoutine = (name:string, routine:NonNullable<RunOptions["routine"]>)=>void;

export function Routines({session,run,disabled}:{session:string|null; run:RunRoutine; disabled:boolean}) {
  const [library,setLibrary]=useState<Library>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [source,setSource]=useState(0);
  const [name,setName]=useState("");
  const [selected,setSelected]=useState<Saved>();
  const [remove,setRemove]=useState(false);
  const [notice,setNotice]=useState("");
  async function change(operation:string,data:object={}) {
    setBusy(true);setError("");setNotice("");
    try {
      const result=await action<Library>("routines",{operation,session,...data});
      setLibrary(result);setName("");setSource(0);setSelected(undefined);setRemove(false);
      if (operation!=="list") setNotice(operation==="save"?"Routine saved on this PC.":"Routine removed.");
    } catch(e) { setError(e instanceof Error ? e.message : "Could not update routines."); }
    finally { setBusy(false); }
  }
  useEffect(()=>{void change("list")},[session]);
  const choice=library?.available.find(item=>item.source===source) ?? library?.available[0];
  return <div className="daily">
    <p>Repeat a verified operation with new inputs. Only its name and operation type are saved. Permissions are checked each time.</p>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!library && !busy && <button className="secondary" onClick={()=>change("list")}>Reload</button>}
    {library && <>
      <h3>Saved routines</h3>
      {!library.saved.length && <p>No saved routines yet.</p>}
      {library.saved.map(item=><div className="routine" key={item.id}>
        <button className="routine-name" aria-expanded={selected?.id===item.id} onClick={()=>{
          setSelected(selected?.id===item.id?undefined:item); setRemove(false);
        }}><Repeat2 size={16}/><span>{item.name}</span><small>{item.title}</small></button>
        {item.id===selected?.id && <form onSubmit={e=>{
          e.preventDefault();
          if (disabled || remove) return;
          const inputs:Record<string,string>={};
          const values=new FormData(e.currentTarget);
          for (const key of Object.keys(item.fields)) inputs[key]=String(values.get(key)??"");
          run(item.name,{id:item.id,inputs});
        }}>
          <p>{item.steps.join(" → ")}</p>
          {Object.entries(item.fields).map(([key,label])=><label key={key}>{label}
            {key==="content"?<textarea name={key} required rows={3} maxLength={2000}/>:
            <input name={key} required maxLength={key.endsWith("path")?300:200} autoComplete="off" type={key==="budget"?"number":"text"}
              min={key==="budget"?1:undefined} defaultValue={key==="path" && ["List files","Find files"].includes(item.title)?".":""}/>}
          </label>)}
          <div className="row">
            {!remove && <button className="primary" disabled={disabled || busy}><Play size={14}/>Run routine</button>}
            <button type="button" disabled={busy} className="secondary" onClick={()=>remove?change("remove",{id:item.id}):setRemove(true)}>
              {remove?"Confirm removal":"Remove"}</button>
            {remove && <button type="button" className="secondary" onClick={()=>setRemove(false)}>Cancel</button>}
          </div>
        </form>}
      </div>)}
      <h3>Save from this chat</h3>
      {choice ? <form onSubmit={e=>{e.preventDefault();void change("save",{source:choice.source,name})}}>
        <label>Verified operation<select value={choice.source} onChange={e=>setSource(Number(e.target.value))}>
          {library.available.map(item=><option key={item.source} value={item.source}>{item.title}</option>)}
        </select></label>
        <p>{choice.steps.join(" → ")}</p>
        <label>Routine name<input required maxLength={48} value={name} autoComplete="off" onChange={e=>setName(e.target.value)}/></label>
        <button className="primary" disabled={busy || !name.trim()}>Save routine</button>
      </form>:<p>Try “List files in workspace” or “Create folder Reports” first. Commands and desktop actions cannot be saved.</p>}
    </>}
  </div>;
}

export function ChatControls({session,done,disabled}:{session:string;done:(clear:boolean)=>void;disabled:boolean}) {
  const [choice,setChoice]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  async function confirm() {
    setBusy(true); setError("");
    try {
      await action("sessions/"+session+"/manage",{operation:choice,confirm:true});
      setNotice("Working context forgotten. Messages kept.");setChoice("");done(choice==="clear");
    } catch(e) {setError(e instanceof Error?e.message:"Could not update this chat.")}
    finally {setBusy(false)}
  }
  return <section className="daily"><h3>Current chat</h3>
    <p>Forget context resets remembered answers, files and apps. Clear chat also deletes this chat’s local history. Files, routines and model usage stay intact.</p>
    {choice ? <>
      <p>{choice==="clear"?"Permanently delete this conversation?":"Forget working context for this chat?"}</p>
      <div className="row"><button disabled={disabled||busy} className="primary" onClick={confirm}>{choice==="clear"?"Confirm clear chat":"Confirm forget"}</button>
        <button disabled={busy} className="secondary" onClick={()=>setChoice("")}>Cancel</button></div>
    </>:<div className="row"><button className="secondary" disabled={disabled} onClick={()=>setChoice("forget")}>Forget context</button>
      <button className="secondary" disabled={disabled} onClick={()=>setChoice("clear")}>Clear chat</button></div>}
    {notice && !choice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

type Check = {name:string;ready:boolean;optional:boolean;hint:string};
export function Setup() {
  const [checks,setChecks]=useState<Check[]>();
  const [failed,setFailed]=useState(false);
  function load(){
    setFailed(false);
    api<{checks:Check[]}>("readiness").then(result=>setChecks(result.checks)).catch(()=>setFailed(true));
  }
  useEffect(load,[]);
  return <details className="setup daily">
    <summary>Setup check <span>{failed?"Unavailable":!checks?"Checking…":checks.every(x=>x.optional||x.ready)?"Essentials ready":"Needs attention"}</span></summary>
    {checks?.map(item=><div key={item.name}>
      <div className="row">{item.ready?<CircleCheck size={15}/>:<CircleAlert size={15}/>}
        {item.name}{item.optional?" · Optional":""} · {item.ready?"Ready":"Missing"}</div>
      {!item.ready && <p>{item.hint}</p>}
    </div>)}
    <button className="secondary" onClick={load}>Check again</button>
  </details>;
}
