// @vitest-environment jsdom
// Fresh SAP data announced: page loaders and the planning context load again (9 Dec 2026).
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fakeServer } from "../test/fakeServer.js";
import usePlanning from "../planning/usePlanning.js";
import { announceDataRefreshed } from "./dataRefreshed.js";

describe("data refreshed", () => {
  it("makes a page's planning data load again, keeping what it shows meanwhile", async () => {
    let n = 0;
    const server = fakeServer({ "GET /api/planning/overview": () => ({ version: ++n }) });
    const { result } = renderHook(() => usePlanning("overview", { fy: 2026 }));
    await waitFor(() => expect(result.current.data).toEqual({ version: 1 }));
    act(() => announceDataRefreshed());
    await waitFor(() => expect(result.current.data).toEqual({ version: 2 }));
    expect(server.calls.filter((c) => c.path.startsWith("/api/planning/overview")).length).toBe(2);
  });

  it("does nothing for a loader that is waiting (disabled)", async () => {
    const server = fakeServer({ "GET /api/planning/overview": { version: 1 } });
    renderHook(() => usePlanning("overview", {}, { enabled: false }));
    act(() => announceDataRefreshed());
    await new Promise((r) => setTimeout(r, 50));
    expect(server.calls.filter((c) => c.path.startsWith("/api/planning/overview")).length).toBe(0);
  });
});
