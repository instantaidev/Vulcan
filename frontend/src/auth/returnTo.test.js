import { describe, expect, it } from "vitest";
import { safeReturnTo } from "./returnTo.js";

describe("safeReturnTo", () => {
  it("keeps internal paths with query and hash", () => {
    expect(safeReturnTo("/finance/billing")).toBe("/finance/billing");
    expect(safeReturnTo("/sales/orders?status=Open#top")).toBe("/sales/orders?status=Open#top");
  });
  it.each([
    "https://evil.example/x", "//evil.example", "/\\evil.example", "javascript:alert(1)", "evil", "", null, undefined,
    "/login", "/login?x=1", "/forgot-password/verify", "/reset-password", "/password-updated", "/\n/evil",
    `/${"a".repeat(600)}`,
  ])("ignores %s", (raw) => {
    expect(safeReturnTo(raw)).toBeNull();
  });

  it("never lands on Settings after a sign-in (client, 1 Dec 2026)", () => {
    expect(safeReturnTo("/settings")).toBeNull();
    expect(safeReturnTo("/settings/users")).toBeNull();
    expect(safeReturnTo("/planning/sales-overview?division=MMP")).toBe("/planning/sales-overview?division=MMP");
  });
});
