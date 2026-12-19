import { useEffect, useRef, useState } from "react";
import { apiUrl, authHeaders } from "../api/client";
import type { TaskEvent } from "../api/types";

/** Parse a chunk of a server-sent-events stream into complete messages. */
export function parseSSE(buffer: string): { messages: { event: string; data: string }[]; rest: string } {
  const messages: { event: string; data: string }[] = [];
  const blocks = buffer.split(/\r?\n\r?\n/);
  const rest = blocks.pop() ?? "";
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split(/\r?\n/)) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    if (data.length) messages.push({ event, data: data.join("\n") });
  }
  return { messages, rest };
}

/**
 * Live task timeline over SSE. Uses fetch (not EventSource) so the JWT goes in
 * the Authorization header instead of the URL.
 */
export function useEventStream(taskId: string, onEvent?: (event: TaskEvent) => void) {
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const callback = useRef(onEvent);
  callback.current = onEvent;

  useEffect(() => {
    const controller = new AbortController();
    let lastId = 0;
    setEvents([]);

    async function run(): Promise<void> {
      while (!controller.signal.aborted) {
        try {
          const response = await fetch(apiUrl(`/tasks/${taskId}/events/stream?after_id=${lastId}`), {
            headers: { ...authHeaders(), Accept: "text/event-stream" },
            signal: controller.signal,
          });
          if (!response.ok || !response.body) throw new Error(`stream ${response.status}`);
          setConnected(true);
          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = "";
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const parsed = parseSSE(buffer);
            buffer = parsed.rest;
            for (const message of parsed.messages) {
              if (message.event === "end") {
                setConnected(false);
                return;
              }
              if (message.event === "task_event") {
                const event = JSON.parse(message.data) as TaskEvent;
                lastId = Math.max(lastId, event.id);
                setEvents((prev) => (prev.some((e) => e.id === event.id) ? prev : [...prev, event]));
                callback.current?.(event);
              }
            }
          }
        } catch {
          if (controller.signal.aborted) return;
        }
        setConnected(false);
        await new Promise((resolve) => setTimeout(resolve, 2000)); // reconnect
      }
    }

    void run();
    return () => controller.abort();
  }, [taskId]);

  return { events, connected };
}
