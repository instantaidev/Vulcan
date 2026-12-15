// Per-entity table columns and filter fields (mirrors the backend whitelist in app/sources/*).
import { STATUS_COLORS, money, num } from "./format.js";

const status = (row) => (
  <>
    <span className="dot" style={{ background: STATUS_COLORS[row.status] || "#9aa3ad" }} />
    {row.status}
    {row.overdue && <span className="tag-overdue">Overdue</span>}
  </>
);

export const OPS_BY_TYPE = {
  str: ["eq", "ne", "contains"],
  num: ["eq", "ne", "gt", "ge", "lt", "le", "between"],
  date: ["eq", "ne", "gt", "ge", "lt", "le", "between"],
  enum: ["eq", "ne"],
  bool: ["eq", "ne"],
};
export const OP_LABELS = { eq: "=", ne: "≠", gt: ">", ge: "≥", lt: "<", le: "≤", contains: "contains", between: "between" };

export const ENTITIES = {
  orders: {
    recordType: "order",
    keyField: "salesOrder",
    columns: [
      { key: "salesOrder", label: "Order" },
      { key: "createdOn", label: "Created" },
      { key: "customer", label: "Customer" },
      { key: "orderType", label: "Type" },
      { key: "salesOrg", label: "Sales org" },
      { key: "status", label: "Status", render: status },
      { key: "netAmount", label: "Net value", num: true, render: (r) => money(r.netAmount, r.currency) },
    ],
    filterFields: [
      { field: "salesOrder", label: "Order", type: "str" },
      { field: "customer", label: "Customer", type: "str" },
      { field: "salesOrg", label: "Sales org", type: "str" },
      { field: "orderType", label: "Type", type: "str" },
      { field: "status", label: "Status", type: "enum", values: ["Open", "In Process", "Completed", "Not Set"] },
      { field: "netAmount", label: "Net value", type: "num" },
      { field: "createdOn", label: "Created", type: "date" },
      { field: "currency", label: "Currency", type: "str" },
    ],
  },
  billing: {
    recordType: "billing-document",
    keyField: "billingDocument",
    columns: [
      { key: "billingDocument", label: "Document" },
      { key: "billingDate", label: "Billed on" },
      { key: "customer", label: "Customer" },
      { key: "docType", label: "Type" },
      { key: "salesOrg", label: "Sales org" },
      { key: "status", label: "Status", render: status },
      { key: "netAmount", label: "Net value", num: true, render: (r) => money(r.netAmount, r.currency) },
    ],
    filterFields: [
      { field: "billingDocument", label: "Document", type: "str" },
      { field: "customer", label: "Customer", type: "str" },
      { field: "salesOrg", label: "Sales org", type: "str" },
      { field: "docType", label: "Type", type: "str" },
      { field: "status", label: "Status", type: "enum", values: ["Billed", "Cancelled"] },
      { field: "netAmount", label: "Net value", type: "num" },
      { field: "billingDate", label: "Billed on", type: "date" },
      { field: "currency", label: "Currency", type: "str" },
    ],
  },
  "production-orders": {
    recordType: "production-order",
    keyField: "order",
    columns: [
      { key: "order", label: "Order" },
      { key: "material", label: "Material" },
      { key: "scheduledEnd", label: "Due" },
      { key: "status", label: "Status", render: status },
      { key: "plannedQty", label: "Planned", num: true, render: (r) => `${num(r.plannedQty)} ${r.unit || ""}` },
      { key: "confirmedQty", label: "Confirmed", num: true, render: (r) => `${num(r.confirmedQty)} ${r.unit || ""}` },
      { key: "plant", label: "Plant" },
    ],
    filterFields: [
      { field: "order", label: "Order", type: "str" },
      { field: "material", label: "Material", type: "str" },
      { field: "status", label: "Status", type: "enum", values: ["Created", "Released", "In Progress", "Completed"] },
      { field: "overdue", label: "Overdue", type: "bool" },
      { field: "plannedQty", label: "Planned qty", type: "num" },
      { field: "confirmedQty", label: "Confirmed qty", type: "num" },
      { field: "scheduledEnd", label: "Due date", type: "date" },
      { field: "orderType", label: "Type", type: "str" },
    ],
  },
};

// Same checks as the backend; lets the UI and the assistant fail fast with a useful message.
export function normalizeFilter(entity, { field, op, value }) {
  const def = ENTITIES[entity].filterFields.find((f) => f.field === field);
  if (!def) {
    return { error: `Unknown filter field '${field}'. Allowed fields: ${ENTITIES[entity].filterFields.map((f) => f.field).join(", ")}.` };
  }
  if (!OPS_BY_TYPE[def.type].includes(op)) {
    return { error: `Operator '${op}' is not allowed for '${field}'. Allowed: ${OPS_BY_TYPE[def.type].join(", ")}.` };
  }
  const one = (v) => {
    if (def.type === "num") return Number.isFinite(Number(v)) && v !== "" ? Number(v) : null;
    if (def.type === "date") return /^\d{4}-\d{2}-\d{2}$/.test(String(v)) ? String(v) : null;
    if (def.type === "bool") return String(v).toLowerCase() === "true" ? true : String(v).toLowerCase() === "false" ? false : null;
    if (def.type === "enum") return def.values.find((x) => x.toLowerCase() === String(v).toLowerCase()) ?? null;
    return String(v ?? "").trim() || null;
  };
  const expect = { num: "a number", date: "a date as YYYY-MM-DD", bool: "true or false", enum: `one of: ${def.values?.join(", ")}`, str: "text" }[def.type];
  if (op === "between") {
    const pair = Array.isArray(value) ? value.map(one) : null;
    if (!pair || pair.length !== 2 || pair.includes(null)) return { error: `'${field}' between needs [from, to], each ${expect}.` };
    return { filter: { field, op, value: pair } };
  }
  const v = one(value);
  if (v === null) return { error: `'${field}' needs ${expect}. Got ${JSON.stringify(value)}.` };
  return { filter: { field, op, value: v } };
}
