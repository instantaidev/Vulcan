import { afterEach } from "vitest";

// React Testing Library only needs cleaning up in the DOM environment.
afterEach(async () => {
  if (typeof document !== "undefined") {
    const { cleanup } = await import("@testing-library/react");
    cleanup();
  }
});
