// Responses holding the numbers of the Employee designs. Used by the tests and by the pixel-conformance script, so a page
// can be compared with its design PNG. Not used by the app.
const L = 1e5;

export const designOpening = () => ({
  source: "simulated", asOf: "2026-11-24", fy: 2026, fyLabel: "FY 26-27", currentMonth: "2026-11", delayOrders: 5, currency: "INR",
  months: [["2026-09", "Sep", 2000], ["2026-10", "Oct", 5000], ["2026-11", "Nov", 8000], ["2026-12", "Dec", 4000], ["2027-01", "Jan", 6000],
    ["2027-02", "Feb", 6000], ["2027-03", "Mar", 7000]].map(([month, label, value]) => ({ month, label, value })),
  recentSales: [["2026-06", "Jun", 3000], ["2026-07", "Jul", 4500], ["2026-08", "Aug", 2500], ["2026-09", "Sep", 6000],
    ["2026-10", "Oct", 5000], ["2026-11", "Nov", 1500]].map(([month, label, value]) => ({ month, label, value })),
  cards: {
    totalSales: { value: 1000000, from: "2026-04", to: "2026-11", changePercent: 12.5, against: "last year" },
    currentMonthly: { month: "2026-11", value: 1800000, changePercent: 8.3, against: "last month" },
    pendingMonthly: { month: "2026-11", value: 1251258, target: 3000000, changePercent: -7, against: "target" },
    quarterly: { quarter: 3, value: 1442100, changePercent: 8.3, against: "Q2 2026" },
    frozenTarget: { month: "2026-11", frozen: true, target: 3000000, achieved: 1800000, remaining: 1200000 },
    efficiency: { month: "2026-11", value: 60, target: 100 },
  },
  monthlySummary: ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"].map((label, i) => ({
    month: label, label, sales: [6, 7.5, 8.5, 9.5, 11, 10.2, 11, 11.5, 12.2, 12.8, 13.4, 13.9][i] * L, target: [6.6, 8, 9, 10.2, 11.6, 11, 11.8, 12.2, 13, 13.4, 14, 14.4][i] * L,
  })),
  quarterlySummary: [["Q1", 14, 17], ["Q2", 20, 24], ["Q3", 26, 31], ["Q4", 34, 38]].map(([label, s, t]) => ({ quarter: Number(label[1]), label, sales: s * L, target: t * L })),
});

// ---- planning context and the Planning Week Update rows of the design -------------------------------------------------
export const designContext = (over = {}) => ({
  source: "simulated", asOf: "2026-11-24", asOfPinned: true, currentFy: 2026,
  fyList: [{ fy: 2026, label: "FY 26-27" }],
  currentWeek: { fy: 2026, week: 34, label: "W34", start: "2026-11-18", end: "2026-11-24", range: "18 Nov — 24 Nov" },
  months: { 2026: [] }, frozen: {}, frozenThrough: "2026-10", frozenThroughLabel: "Oct 26 and earlier frozen",
  divisions: [{ id: "MMP", label: "MMP" }], customers: [],
  statuses: [{ id: "released", label: "Released", tone: "green" }, { id: "in-process", label: "In Process", tone: "blue" }, { id: "hold", label: "Hold", tone: "amber" },
             { id: "dispatched", label: "DISPATCHED", tone: "green", system: true }],
  categories: [{ id: "design", label: "Design" }, { id: "process", label: "Process" }, { id: "rm", label: "RM" }, { id: "production", label: "Production" },
               { id: "customer-clearance", label: "Customer Clearance" }],
  reasons: [{ id: "design-change", label: "Design change", category: "design", counts: true }, { id: "process-delay", label: "Process delay", category: "process", counts: true },
            { id: "rm-shortage", label: "RM shortage", category: "rm", counts: true }, { id: "machine", label: "Machine breakdown", category: "production", counts: true },
            { id: "customer", label: "Waiting for Customer clearance", category: "customer-clearance", counts: false }],
  graceWeeks: 1, dispatchTag: "SL10",
  remarkOptions: ["Design Release Pending", "Process Release Pending", "RM Pending", "In Process", "Under Assembly", "Under Painting", "Ready", "Hold", "Under Final Inspection"],
  capabilities: ["plan-edit", "delay-edit", "email-reports"],
  notifications: { openDelaysWithoutReason: 4 }, sourceInfo: { source: "simulated", syncedAt: null, asOfPinned: true }, unavailableFields: [],
  ...over,
});

const row = (n, item, sch, customer, material, product, po, status, statusLabel, qty, open, value, remarks, over = {}) => ({
  lineId: `SO-${n}/${item}/${sch}`, salesOrder: `SO-${n}`, item: String(item), scheduleLine: String(sch), customerId: customer, customerName: customer, division: "MMP",
  designNo: null, repeat: null, customerPo: po, material, product, qty, openQty: open, unit: "PC", unitPrice: value / qty, value, currency: "INR",
  customerDeliveryDate: "2027-01-04", dispatchDate: null, sapStatus: "A", plannedFy: 2026, plannedWeek: 40, plannedWeekLabel: "W40", plannedWeekStart: "2026-12-30",
  plannedWeekEnd: "2027-01-05", plannedMonth: "2027-01", status, statusLabel, remarks, delayReason: null, delayReasonLabel: null, delayCategory: null, delayRemarks: "",
  communicatedWeek: null, communicatedFy: null, version: 0, updatedBy: null, updatedAt: null, dispatched: false, lateByWeeks: -6, isDelayed: false, withinGrace: false,
  countedDelay: false, notCounted: null, overdue: false, locked: false, customerSlipWeeks: 0, unavailableFields: [], sapStatusLabel: "", ...over,
});

export const designPlanning = () => ({
  source: "simulated", asOf: "2026-11-24", asOfPinned: true, page: 1, pageSize: 50, total: 6, unavailableFields: [],
  summary: { lines: 6, value: 4945000, overdue: 0, complete: 0 },
  totals: { orderQty: 13500, openQty: 4600, totalPrice: 4945000 },
  items: [
    row("000123", 10, "0010", "ABC Industries", "MAT-1001", "Hydraulic Cylinder", "PO-45872", "released", "Released", 1000, 200, 250000, "On track.."),
    row("000124", 20, "0010", "Global Tech", "MAT-1002", "Gear Assembly", "PO-45873", "in-process", "In Process", 2500, 500, 875000, ""),
    row("000125", 10, "0020", "Sunrise Co.", "MAT-1003", "Control Valve", "PO-45874", "hold", "Hold", 800, 300, 520000, "Customer approval.."),
    row("000126", 30, "0010", "Vertex Solutions", "MAT-1004", "Pump Unit", "PO-45875", "released", "Released", 1600, 400, 625000, ""),
    row("000127", 10, "0030", "Crown Energy", "MAT-1005", "Motor Housing", "PO-45876", "in-process", "In Process", 1500, 600, 625000, "Production.."),
    row("000128", 20, "0010", "Delta Corp", "MAT-1006", "Frame Structure", "PO-45877", "released", "Released", 2000, 800, 550000, ""),
  ],
});

// ---- Delay Report (design numbers) ------------------------------------------------------------------------------------
const delayRow = (n, item, sch, customer, material, product, qty, value) => row(n, item, sch, customer, material, product, `PO-${n}`, "released", "Released", qty, qty, value, "", {
  customerDeliveryDate: "2027-01-14", plannedWeek: 45, plannedWeekLabel: "W45", plannedWeekStart: "2027-02-03", plannedWeekEnd: "2027-02-09", plannedMonth: "2027-02",
  lateByWeeks: 3, isDelayed: true, countedDelay: true, overdue: true, delayReason: null, delayReasonLabel: null, delayCategory: null,
});

export const designDelays = () => ({
  source: "simulated", asOf: "2026-11-24", asOfPinned: true, fy: 2026, month: null, page: 1, pageSize: 50, total: 8, unavailableFields: [],
  kpis: { openDelays: 12, dispatchedLate: 3, averageDelay: 0.5, topReason: { category: "production", label: "Production", rising: false } },
  distribution: [["design", "Design", 2, 16.7], ["process", "Process", 2, 16.7], ["rm", "RM", 3, 25], ["production", "Production", 4, 33.3], ["customer-clearance", "Customer Clearance", 1, 8.3]]
    .map(([category, label, count, share]) => ({ category, label, count, share })),
  employee: {
    totalOrders: 48, delayedOrders: 12, avgDelayDays: 3.8, avgDelayDaysPrevWeek: 2.1, onTime: 36, onTimePercent: 75, affectedCustomers: 8, totalCustomers: 25,
    byCustomer: [["ABC Industries", 3, 25], ["Global Tech", 2, 16.7], ["Vertex Solutions", 2, 16.7], ["Delta Corp", 1, 8.3], ["Others", 4, 33.3]].map(([customer, count, share]) => ({ customer, count, share })),
  },
  totals: { orderQty: 13500, openQty: 13500, totalPrice: 49500 },
  items: [
    delayRow("000123", 10, "0010", "ABC Industries", "MAT-1001", "Hydraulic Cylinder", 1000, 250000),
    delayRow("000124", 20, "0010", "Global Tech", "MAT-1002", "Gear Assembly", 2500, 875000),
    delayRow("000125", 10, "0020", "Sunrise Co.", "MAT-1003", "Control Valve", 800, 520000),
    delayRow("000126", 30, "0010", "Vertex Solutions", "MAT-1004", "Pump Unit", 1600, 625000),
    delayRow("000127", 10, "0030", "Crown Energy", "MAT-1005", "Motor Housing", 1500, 625000),
    delayRow("000128", 20, "0010", "Delta Corp", "MAT-1006", "Frame Structure", 2000, 550000),
    delayRow("000129", 10, "0020", "Skyline Ltd", "MAT-1007", "Assembly Kit", 900, 280000),
    delayRow("000130", 30, "0010", "Techline Works", "MAT-1008", "Cooling System", 1600, 790000),
  ],
});
