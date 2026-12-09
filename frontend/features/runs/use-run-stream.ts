"use client";

import { useEffect, useEffectEvent } from "react";
import { API_BASE, ApiRequestError, fetchLiveState, type ApiEvent, type RunSnapshot } from "@/lib/api";

export function useRunStream(
  runId: string | undefined,
  onEvent: (event: ApiEvent) => void,
  onState: (snapshot: RunSnapshot) => void,
  onMissing: (id: string) => void,
) {
  const receive = useEffectEvent(onEvent);
  const reconcile = useEffectEvent(onState);
  const missing = useEffectEvent(onMissing);
  useEffect(() => {
    if (!runId) return;
    const id = runId;
    let disposed = false;
    let busy = false;
    let dirty = false;
    let cursor = 0;
    let backoff = 1000;
    let timer: number | undefined;
    let retry: number | undefined;
    let socket: WebSocket;

    function schedule() {
      dirty = true;
      if (!disposed && !busy && timer === undefined) {
        timer = window.setTimeout(refresh, 180);
      }
    }
    async function refresh() {
      timer = undefined;
      if (disposed) return;
      busy = true;
      dirty = false;
      try {
        const state = await fetchLiveState(id);
        if (!disposed) reconcile(state);
      } catch (error) {
        if (!disposed && error instanceof ApiRequestError && error.status === 404) missing(id);
      } finally {
        busy = false;
        if (dirty) schedule();
      }
    }
    function connect() {
      const url = new URL(API_BASE + "/ws/runs/" + encodeURIComponent(id));
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      url.searchParams.set("after", String(cursor));
      socket = new WebSocket(url);
      socket.onopen = () => {
        backoff = 1000;
        schedule();
      };
      socket.onmessage = message => {
        if (disposed) return;
        try {
          const event = JSON.parse(message.data) as ApiEvent;
          if (event.run_id !== id || !event.event_id) return;
          if (event.sequence !== undefined && event.sequence <= cursor) return;
          cursor = event.sequence ?? cursor;
          receive(event);
          schedule();
        } catch {
          schedule();
        }
      };
      socket.onclose = () => {
        if (disposed) return;
        schedule();
        retry = window.setTimeout(connect, backoff);
        backoff = Math.min(backoff * 2, 10000);
      };
    }
    connect();
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      window.clearTimeout(retry);
      socket.close();
    };
  }, [runId]);
}
