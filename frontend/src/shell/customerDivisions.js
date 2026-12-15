// A customer can have lines in several departments (client, 5 Dec 2026: 4M Solutions in UNC, MMP, MPD and FDR). The
// context sends `divisions` (most lines first) beside `division` (the first); older data has only `division`.
export const divisionsOf = (c) => c.divisions ?? [c.division];

/** Does the customer have lines in any of the departments? An empty list means no department filter. */
export const inDivisions = (c, list) => !list.length || divisionsOf(c).some((d) => list.includes(d));
