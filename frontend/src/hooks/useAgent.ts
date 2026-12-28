import { useCallback, useLayoutEffect, useRef, useState } from "react";
import type { AgentEvent, RunOptions, ApprovalHandler } from "../lib/types";

const MAX_RECONNECTS = 5;
const RECONNECT_DELAY_MS = 3000;

export interface AgentClient {
  events: AgentEvent[];
  isConnected: boolean;
  isRunning: boolean;
  currentSessionId: string | null;
  pendingApproval: AgentEvent | null;
  sendGoal: (goal: string, options?: RunOptions) => void;
  sendApproval: ApprovalHandler;
  dismissApproval: ApprovalHandler;
  toggleReview: ApprovalHandler;
  selectSession: (sessionId: string) => void;
  newSession: () => void;
  reconnect: () => void;
}

function socketUrl(): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws/agent`;
}

export function useAgent(): AgentClient {
  const socketRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const reconnectCountRef = useRef(0);
  const [attempt, setAttempt] = useState(0);
  const busy = useRef(false);
  const citation = useRef<RunOptions["citation"]>();
  const reconnect = useCallback(() => {
    reconnectCountRef.current = 0;
    setAttempt(value => value + 1);
  }, []);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [isConnected, setIsConnected] = useState(false);
  const [isRunning, setIsRunning] = useState(false);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [pendingApproval, setPendingApproval] = useState<AgentEvent | null>(null);

  const appendEvent = useCallback((event: AgentEvent) => {
    setEvents((current) => [...current.slice(-99), event]);
  }, []);

  // Start connecting before the sidebar and model settings request their data.
  useLayoutEffect(() => {
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      const socket = new WebSocket(socketUrl());
      socketRef.current = socket;

      socket.onopen = () => {
        if (disposed) return socket.close();
        reconnectCountRef.current = 0;
        setIsConnected(true);
      };

      socket.onmessage = (message: MessageEvent<string>) => {
        if (disposed) return;
        let event: AgentEvent;
        try {
          const parsed: unknown = JSON.parse(message.data);
          if (!parsed || typeof parsed !== "object" || !("event" in parsed)) return;
          event = parsed as AgentEvent;
        } catch {
          socket.close();
          return;
        }

        if (event.event === "session_created" && typeof event.session_id === "string") {
          setCurrentSessionId(event.session_id);
        }
        if (event.event === "approval_required") setPendingApproval(event);
        if (event.event === "task_started") { busy.current = true; setIsRunning(true); }
        if (["task_completed", "task_failed", "approval_denied", "error", "clarification", "approval_required"].includes(event.event)) {
          busy.current = event.event === "approval_required";
          setIsRunning(false);
        }
        if (["task_completed","task_failed","approval_denied","error"].includes(event.event)) setPendingApproval(null);
        if (event.report?.planner === "document") event.citation = citation.current;
        appendEvent(event);
      };

      socket.onerror = () => socket.close();
      socket.onclose = () => {
        if (disposed) return;
        socketRef.current = null;
        if (busy.current) appendEvent({ event: "error", message: "Connection lost. Pending approvals have expired. Check session history before repeating a task. For an interrupted app review, type retry in this chat to check for remaining steps." });
        busy.current = false;
        setIsConnected(false);
        setPendingApproval(null);
        setIsRunning(false);
        if (reconnectCountRef.current >= MAX_RECONNECTS) return;
        reconnectCountRef.current += 1;
        reconnectTimerRef.current = window.setTimeout(connect, RECONNECT_DELAY_MS);
      };
    };

    connect();
    return () => {
      disposed = true;
      if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
      socketRef.current?.close();
      socketRef.current = null;
    };
  }, [appendEvent, attempt]);

  const send = useCallback((payload: Record<string, unknown>) => {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      appendEvent({ event: "error", message: "Not connected to the agent server. Wait for reconnection and try again." });
      busy.current = false;
      setIsRunning(false);
      return;
    }
    busy.current = true;
    socket.send(JSON.stringify(payload));
  }, [appendEvent]);

  const sendGoal = useCallback((goal: string, options: RunOptions = {}) => {
    const cleanGoal = goal.trim();
    if (!cleanGoal || busy.current) return;
    setPendingApproval(null);
    setIsRunning(true);
    const {citation: reference, ...request} = options;
    citation.current = reference;
    send({ type: "run_goal", goal: cleanGoal, ...(currentSessionId ? { session_id: currentSessionId } : {}), ...request });
  }, [currentSessionId, send]);

  const decide = useCallback((event: AgentEvent, type: "approve" | "deny" | "pause" | "resume", rememberApp = false) => {
    if (event !== pendingApproval || !event.approval_id || !event.session_id) return;
    setPendingApproval(null);
    setIsRunning(true);
    send({ type, approval_id: event.approval_id, session_id: event.session_id, remember_app: rememberApp });
  }, [pendingApproval, send]);
  const sendApproval: ApprovalHandler = (event, rememberApp) => decide(event, "approve", rememberApp);
  const dismissApproval: ApprovalHandler = (event) => decide(event, "deny");
  const toggleReview: ApprovalHandler = event => decide(event,event.paused?"resume":"pause");
  const selectSession = useCallback((sessionId: string) => {
    setCurrentSessionId(sessionId);
    setEvents([]);
    setPendingApproval(null);
  }, []);
  const newSession = useCallback(() => {
    setCurrentSessionId(null);
    setEvents([]);
    setPendingApproval(null);
    setIsRunning(false);
  }, []);

  return { events, isConnected, isRunning, currentSessionId, pendingApproval, sendGoal, sendApproval, dismissApproval, toggleReview, selectSession, newSession, reconnect };
}
