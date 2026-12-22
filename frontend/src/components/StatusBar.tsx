import { PanelLeft, PanelRight, RefreshCw } from "lucide-react";

interface StatusBarProps {
  title: string;
  connected: boolean;
  sidebar: boolean;
  inspector: boolean;
  onSidebar: () => void;
  onInspector: () => void;
  reconnect: () => void;
}

export default function StatusBar(props: StatusBarProps) {
  return <header className="topbar">
    <button className="icon-button" aria-label="Toggle sessions" title="Toggle sessions" aria-expanded={props.sidebar} onClick={props.onSidebar}><PanelLeft size={18}/></button>
    <span className="separator" />
    <span className="session-title truncate" title={props.title}>{props.title}</span>
    {props.connected ? <span className="connection"><i className="light online"/>Connected</span>
      : <button className="connection reconnect" onClick={props.reconnect}><RefreshCw size={14}/>Reconnect</button>}
    <span className="separator"/>
    <button className="inspect-toggle" title="Toggle inspector" aria-label="Inspector" aria-expanded={props.inspector} onClick={props.onInspector}>
      <PanelRight size={17}/><span>Inspector</span>
    </button>
  </header>;
}
