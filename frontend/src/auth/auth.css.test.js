import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const css = readFileSync(new URL("./auth.css", import.meta.url), "utf8");

describe("auth.css", () => {
  it("carries the design tokens and measurements", () => {
    for (const t of ["--gray-500-muted: #89939d", "--gray-300-borders: #c6cdd3", "--danger-errors: #d45342",
      "--danger-light-background: #fce4e1", "--success-postive: #25a779", "--primary: #2563eb", "--auth-ink: #0b2442",
      "#0d478a", "#3b82f6", "rgba(124, 58, 237, 0.3)", "height: 56px", "border-radius: 14px", "width: 96px", "max-width: 579px", "745fr", "695fr", "padding: 0 46px 40px 70px", "max(40px, 25.33vh)", "15.15vh", "left: 25px", "width: 610px", "height: 243px", "blur(50px)", "bottom: 81px", "width: 272px", "height: 128px"]) {
      expect(css).toContain(t);
    }
  });
  it("keeps the design's 11 px placeholder and light 11 px Remember me", () => {
    expect(css).toMatch(/::placeholder\s*\{[^}]*font-size:\s*11px/);
    expect(css).toMatch(/\.check\s*\{[^}]*font-size:\s*11px;\s*font-weight:\s*300/);
  });
  it("does not copy the export's absolute positioning of content", () => {
    // the form column is positioned by flow (fixed top offset, grid), never by the export's absolute 815 / 214 px
    expect(css).not.toMatch(/(?<!margin-)left:\s*815px/);
    expect(css).not.toMatch(/(?<!padding-)(?<!margin-)top:\s*214px/);
  });
});
