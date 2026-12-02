"use client";

import { useEffect, useRef, useState } from "react";

import type {
  AnomalyAssessment,
  MachineState,
  Metrics,
  Prediction,
  SimulatorStatus,
} from "@/lib/api";
import { UNAUTHORIZED_EVENT } from "@/lib/api";
import { config } from "@/lib/config";

/** Events from GET /api/v1/ws/live (services/api/app/api/v1/routes/live.py). */
export type ReadingItem = {
  id: string;
  machine_id: string;
  factory_id: string;
  time: string;
  metrics: Metrics;
  sim_health?: number | null;
  state: MachineState;
  reasons: string[];
};

export type LiveEvent =
  | { type: "hello"; simulator: SimulatorStatus | null; sites?: string[] }
  | { type: "readings"; items: ReadingItem[] }
  | {
      type: "state";
      id: string;
      machine_id: string | null;
      state: MachineState;
      reasons: string[];
      since: string;
    }
  | { type: "simulator"; status: SimulatorStatus }
  | { type: "predictions"; items: Prediction[] }
  | { type: "anomalies"; items: AnomalyAssessment[] }
  | { type: "drift"; items: { kind: string; feature: string | null }[] }
  // Milestone 8: the server reduces every event to the caller's sites; these two are bare
  // "something changed, refetch" signals (counts and recipient lists are not sent).
  | { type: "alerts" }
  | { type: "notifications" }
  | { type: "heartbeat"; time: string };

export type ConnectionState = "connecting" | "open" | "reconnecting";

export function liveUrl(apiBaseUrl: string = config.apiBaseUrl): string {
  const url = new URL("/api/v1/ws/live", apiBaseUrl);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

/** Exponential backoff with jitter, capped at 15 s. */
export function reconnectDelayMs(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(15_000, 500 * 2 ** attempt);
  return Math.round(base * (0.8 + 0.4 * random()));
}

/**
 * Subscribe to the live stream. Reconnects automatically; `onEvent` always sees the
 * latest callback without re-opening the socket.
 */
export function useLiveStream(onEvent: (event: LiveEvent) => void): ConnectionState {
  const [state, setState] = useState<ConnectionState>("connecting");
  const handler = useRef(onEvent);
  useEffect(() => {
    handler.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let closed = false;

    const connect = () => {
      socket = new WebSocket(liveUrl());
      socket.onopen = () => {
        attempt = 0;
        setState("open");
      };
      socket.onmessage = (msg) => {
        try {
          handler.current(JSON.parse(String(msg.data)) as LiveEvent);
        } catch {
          // ignore malformed frames
        }
      };
      socket.onclose = (ev) => {
        if (closed) return;
        // 1008 = the server refused or ended the session: let the app return to sign-in.
        if (ev.code === 1008) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
        setState("reconnecting");
        timer = setTimeout(connect, reconnectDelayMs(attempt++));
      };
      socket.onerror = () => socket?.close();
    };

    connect();
    return () => {
      closed = true;
      clearTimeout(timer);
      socket?.close();
    };
  }, []);

  return state;
}
