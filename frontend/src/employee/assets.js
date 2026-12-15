// The design's SVG icons, copied from `Vulcan Design Folder ( Employee )` into assets/employee/<page>/.
// `svg("opening", "bell0")` returns the file's URL. A missing name returns "" so a typo shows as a broken image in tests.
const files = import.meta.glob("../assets/employee/*/*.svg", { eager: true, query: "?url", import: "default" });

export function svg(page, name) {
  return files[`../assets/employee/${page}/${name}.svg`] ?? "";
}

// Sidebar icons: navy when the item is idle, white on the filled (active) item.
export const NAV_ICONS = {
  "opening-sheet": { idle: ["planning", "chart-no-axes-column-increasing0"], active: ["opening", "chart-no-axes-column-increasing0"] },
  "sales-plan": { idle: ["opening", "calendar-days0"], active: ["planning", "calendar-days0"] },
  delays: { idle: ["opening", "clock-30"], active: ["delay", "clock-30"] },
  settings: { idle: ["opening", "settings1"], active: ["settings", "settings2"] },
};
