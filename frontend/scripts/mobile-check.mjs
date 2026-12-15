// Phone-width check of the dashboards: loads every main page at 360, 390 and 430 px (and 1440 px as the desktop
// reference), fails when a page scrolls sideways, and saves a screenshot of each.
//
//   1. start the API with simulated data and the dev server:   VITE_API_TARGET=http://localhost:8011 npx vite --port 5175
//   2. node scripts/mobile-check.mjs
//
// Environment: BASE (default http://localhost:5175), WIDTHS (default 360,390,430,1440), OUT (default ./mobile-shots),
// ONLY (comma list of route fragments), CHROME (path of a Chrome / Chrome for Testing binary),
// PLAYWRIGHT_CORE (module path of playwright-core when it is not installed here).
import { mkdirSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const BASE = process.env.BASE || "http://localhost:5175";
const WIDTHS = (process.env.WIDTHS || "360,390,430,1440").split(",").map(Number);
const OUT = process.env.OUT || "./mobile-shots";
const ONLY = process.env.ONLY ? process.env.ONLY.split(",") : null;

const PAGES = [
  ["management", "/planning/sales-overview"], ["management", "/planning/sales-overview/frozen-plan"],
  ["management", "/planning/customer-delays"], ["management", "/settings"], ["management", "/settings/users"],
  ["mmp-planner", "/planning/sales-summary"], ["mmp-planner", "/planning/sales-plan"],
  ["mmp-planner", "/planning/delays"], ["mmp-planner", "/settings"],
  [null, "/login"], [null, "/forgot-password"],
];

function chromePath() {
  if (process.env.CHROME) return process.env.CHROME;
  const cache = join(homedir(), "Library/Caches/ms-playwright");
  const dirs = readdirSync(cache).filter((d) => /^chromium-\d+$/.test(d)).sort().reverse();
  return join(cache, dirs[0], "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing");
}

const { chromium } = await import(process.env.PLAYWRIGHT_CORE || "playwright-core");
mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch({ executablePath: chromePath() });
const rows = [];
let failed = 0;

for (const [persona, route] of PAGES) {
  if (ONLY && !ONLY.some((o) => route.includes(o))) continue;
  for (const width of WIDTHS) {
    const phone = width < 640;
    const ctx = await browser.newContext({ viewport: { width, height: phone ? 800 : 900 }, hasTouch: phone, isMobile: phone, deviceScaleFactor: phone ? 2 : 1 });
    if (persona) await ctx.addInitScript((p) => { try { sessionStorage.setItem("sap-dashboard.persona", p); } catch { /* none */ } }, persona);
    const page = await ctx.newPage();
    await page.goto(BASE + route, { waitUntil: "networkidle" });
    await page.waitForTimeout(600);
    const m = await page.evaluate(() => {
      const de = document.documentElement;
      const wide = [];
      for (const el of document.querySelectorAll("body *")) {
        const r = el.getBoundingClientRect();
        if (r.width && r.right > de.clientWidth + 1 && !el.closest(".m-table-wrap, .m-scroll, .e-grid-scroll, .e-scroll, .sr-only, .sheet, [class*=scroll]")) {
          wide.push(`${el.tagName.toLowerCase()}.${String(el.className || "").split(" ")[0]}`);
          if (wide.length >= 4) break;
        }
      }
      const small = [...document.querySelectorAll("button, select, a[href], input:not([type=hidden]):not([type=checkbox]):not([type=radio])")]
        .filter((el) => { const r = el.getBoundingClientRect(); return r.width && r.height && r.height < 40 && !el.closest(".sr-only"); }).length;
      return { sw: de.scrollWidth, cw: de.clientWidth, wide, small };
    });
    const name = `${(persona || "public")}${route.replace(/\//g, "_")}_${width}`;
    await page.screenshot({ path: join(OUT, `${name}.png`), fullPage: true });
    // `overflow-x: clip` on the page wrappers hides a sideways scroll, so a block sticking out of the screen counts as a failure too
    const bad = m.sw > m.cw || m.wide.length > 0;
    if (bad && phone) failed += 1;
    rows.push(`${bad ? "SCROLLX" : "ok     "} ${String(width).padStart(4)} ${route.padEnd(40)} ${persona ?? ""}  page ${m.sw}/${m.cw}${phone ? `  under-40px controls: ${m.small}` : ""}${bad ? `  wide: ${m.wide.join(" | ")}` : ""}`);
    await ctx.close();
  }
}
await browser.close();
console.log(rows.join("\n"));
console.log(failed ? `\n${failed} phone-width check(s) failed: the page scrolls sideways.` : "\nNo phone-width page scrolls sideways.");
process.exit(failed ? 1 : 0);
