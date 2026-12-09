import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { fetchLiveState, type RunSnapshot } from "@/lib/api";
import { useRunStream } from "./use-run-stream";

vi.mock("@/lib/api", async (getOriginal) => ({
  ...(await getOriginal<typeof import("@/lib/api")>()),
  fetchLiveState: vi.fn(),
}));

class TestSocket {
  static opened: TestSocket[] = [];
  onmessage?: (message: { data: string }) => void;
  onclose?: () => void;
  constructor(readonly url: URL) {
    TestSocket.opened.push(this);
  }
  emit(run_id: string, sequence: number) {
    this.onmessage?.({ data: JSON.stringify({ run_id, event_id: String(sequence), sequence }) });
  }
  close() {
    this.onclose?.();
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.clearAllMocks();
  TestSocket.opened = [];
});

it("batches events and resumes from the last received sequence after a disconnect", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", TestSocket);
  const onEvent = vi.fn();
  const onState = vi.fn();
  const snapshot = { run: { run_id: "r" } } as RunSnapshot;
  vi.mocked(fetchLiveState).mockResolvedValue(snapshot);
  const { unmount } = renderHook(() => useRunStream("r", onEvent, onState, vi.fn()));
  const first = TestSocket.opened[0];
  act(() => {
    first.emit("r", 1);
    first.emit("r", 2);
    first.emit("r", 2);
    first.emit("other", 3);
  });
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(onEvent).toHaveBeenCalledTimes(2);
  expect(fetchLiveState).toHaveBeenCalledTimes(1);
  expect(onState).toHaveBeenCalledWith(snapshot);

  act(() => first.close());
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(TestSocket.opened[1].url.searchParams.get("after")).toBe("2");
  unmount();
  await act(() => vi.advanceTimersByTimeAsync(10000));
  expect(TestSocket.opened).toHaveLength(2);
});

it("ignores an outstanding snapshot after a run switch", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", TestSocket);
  let resolve!: (snapshot: RunSnapshot) => void;
  vi.mocked(fetchLiveState).mockReturnValueOnce(new Promise(done => { resolve = done; }));
  const onState = vi.fn();
  const { rerender, unmount } = renderHook(
    (id: string) => useRunStream(id, vi.fn(), onState, vi.fn()),
    { initialProps: "first" },
  );
  act(() => TestSocket.opened[0].emit("first", 1));
  await act(() => vi.advanceTimersByTimeAsync(200));
  rerender("second");
  await act(async () => resolve({ run: { run_id: "first" } } as RunSnapshot));
  expect(onState).not.toHaveBeenCalled();
  unmount();
});
