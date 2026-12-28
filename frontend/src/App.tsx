import { useEffect, useState } from "react";
import Layout from "./components/Layout";
import { useAgent } from "./hooks/useAgent";
import type { HistoryEntry, RunOptions } from "./lib/types";

export default function App() {
  const agent = useAgent();
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    const last = agent.events[agent.events.length - 1]?.event;
    if (last === "task_completed" || last === "task_failed" || last === "clarification") {
      setRefreshKey((key) => key + 1);
    }
  }, [agent.events]);

  const newSession = () => {
    agent.newSession();
    setRefreshKey(key=>key+1);
    setHistory([]);
  };

  const selectSession = (sessionId: string, entries: HistoryEntry[]) => {
    agent.selectSession(sessionId);
    setHistory(entries);
  };

  const submit = (goal: string, options: RunOptions) => {
    agent.sendGoal(goal, options);
  };

  return <Layout
    activeSessionId={agent.currentSessionId}
    reconnect={agent.reconnect}
    connected={agent.isConnected}
    events={agent.events}
    history={history}
    isRunning={agent.isRunning}
    pendingApproval={agent.pendingApproval}
    refreshKey={refreshKey}
    onNewSession={newSession}
    onSelectSession={selectSession}
    onSubmit={submit}
    onApprove={agent.sendApproval}
    onPause={agent.toggleReview}
    onDeny={agent.dismissApproval}
  />;
}
