export const money = (n, cur = "") =>
  `${cur ? cur + " " : ""}${Number(n).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
export const num = (n) => Number(n).toLocaleString(undefined, { maximumFractionDigits: 1 });

export const STATUS_COLORS = {
  Open: "#e8a33d",
  "In Process": "#3d7be8",
  Completed: "#2f9e6e",
  "Not Set": "#9aa3ad",
  Other: "#9aa3ad",
  Billed: "#2f9e6e",
  Cancelled: "#d1495b",
  Created: "#9aa3ad",
  Released: "#3d7be8",
  "In Progress": "#e8a33d",
};
export const PALETTE = ["#3d7be8", "#e8a33d", "#2f9e6e", "#9a6fd8", "#d1495b", "#3aa6a0"];
