// ISO 8601 calendar weeks on the client (mirror of backend app/planning/calendar.py, client 26 Nov 2026): weeks run
// Monday to Sunday and W1 is the week holding the first Thursday of January, so a year has 52 or 53 weeks.
// A week is written { fy, week } where `fy` is the ISO week-year (the field the API calls plannedFy).
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY = 86_400_000;

/** Monday of ISO week 1 of `year` (UTC ms). */
function week1Monday(year) {
  const jan4 = Date.UTC(year, 0, 4);
  const dow = (new Date(jan4).getUTCDay() + 6) % 7; // Monday = 0
  return jan4 - dow * DAY;
}

/** 52 or 53: the ISO week of 28 December is the year's last week. */
export const weeksInYear = (year) => Math.round((week1Monday(year + 1) - week1Monday(year)) / (7 * DAY));

export const weekStartMs = (year, week) => week1Monday(year) + (week - 1) * 7 * DAY;
export const weekEndMs = (year, week) => weekStartMs(year, week) + 6 * DAY;
const fmt = (ms) => { const d = new Date(ms); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; };

export const weekRange = (year, week) => `${fmt(weekStartMs(year, week))} — ${fmt(weekEndMs(year, week))}`;

/** Weeks a planner may pick: from the current week through the end of the next calendar year. */
export function allowedWeeks(current) {
  const out = [];
  const first = current.year ?? current.fy;
  for (let year = first; year <= first + 1; year += 1) {
    for (let w = year === first ? current.week : 1; w <= weeksInYear(year); w += 1) {
      out.push({ fy: year, year, week: w, value: `${year}-${w}`, label: `W${w}`, text: `W${w} · ${weekRange(year, w)}` });
    }
  }
  return out;
}
