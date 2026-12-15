-- Built by app.pipeline: one row per sales document, item and schedule line, as the client's "ZSO_Table Field R1.xlsx"
-- specifies. Tokens {raw} {core} {mart} are rendered per environment.
--
-- R1 joins: VBAP→VBAK (VBELN); VBAP→VBEP (VBELN, POSNR); VBEP→VBBE (VBELN, POSNR, ETENR); VBAP→VBUP (VBELN, POSNR);
--           VBAK.KUNNR→KNA1 (sold-to); VBAP.MATNR→MARC; VBPA.KUNNR→KNA1 (ship-to).
-- Rows: our earlier selection, kept until the client confirms which lines ZSO R1 shows (R1's own filter, GBSTA <> 'C' alone,
--   gives ~9,400 lines incl. quotations and zero-qty lines, and drops completed lines the history pages need):
--   sales orders and contracts (VBTYP C, I), qty > 0, not rejected, schedule types CP/CN; completed lines are kept with open qty 0.
-- Where R1 names a screen structure, the stored SAP table holding the same values is read:
--   RV45A.ASTTX (status)    → JEST + JSTO + TJ30T (user status, profile ZORD-REE)
--   KOMV.KBETR (conditions) → KONV via VBAK.KNUMV + KPOSN = POSNR (ZP&F, ZCOM, EK02, ZZFP); 0 when absent, as in R1
--   KOMV.MWSBP (tax)        → VBAP.MWSBP
--   SDPARTNERLIST.NAME1     → VBPA partner function ZE (sales employee as a customer record) → KNA1.NAME1
--   MARA.VTEXT (hier. text) → T179T text of the item's product hierarchy VBAP.PRODH (R1's values are those texts)
-- EBEW.LBKUM (Ready Qty): sales order stock (SOBKZ 'E') of the item's own material at its plant (BWKEY = VBAP.WERKS),
--   summed over valuation types (BWTAR). EBEW also holds components bought for the order: those are not the item's stock.
--   NULL (blank, as in R1) when SAP has no such row.
-- Open qty: 0 when completed (GBSTA 'C'); else VBBE.OMENG, or order qty minus billed qty when SAP has no VBBE row.
CREATE TEMP FUNCTION to_num(x STRING) AS (
  IF(ENDS_WITH(x, '-'), -SAFE_CAST(RTRIM(x, '-') AS NUMERIC), SAFE_CAST(x AS NUMERIC)));
CREATE TEMP FUNCTION to_date(x STRING) AS (SAFE.PARSE_DATE('%Y%m%d', x));

CREATE OR REPLACE TABLE `{core}.fct_order_line__staging`
PARTITION BY DATE_TRUNC(customer_delivery_date, MONTH)
CLUSTER BY division_code, customer_id AS
WITH marc_1 AS (
  SELECT matnr, werks, dispo FROM `{raw}.marc`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY matnr, werks ORDER BY dispo) = 1
),
mat_ctrl AS ({material_controllers}),  -- our own MRP controller for some materials (planning.yaml material_controller_map)
mara_1 AS (  -- one row per material: the raw copy can hold a material twice (FL70428058 did, Nov 2026)
  SELECT matnr, bismt, prdha FROM `{raw}.mara`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY matnr ORDER BY LENGTH(vpsta) DESC, vpsta) = 1
),
partner AS (  -- VBPA: the item's partner, else the header's (POSNR 000000)
  SELECT vbeln, posnr, parvw, kunnr FROM `{raw}.vbpa` WHERE parvw IN ('WE', 'ZE')
),
ready AS (
  SELECT vbeln, posnr, matnr, bwkey, SUM(to_num(lbkum)) AS ready_qty FROM `{raw}.ebew`
  WHERE sobkz = 'E'
  GROUP BY 1, 2, 3, 4
),
cond AS (  -- KONV conditions per pricing document and item; percentages are stored x10
  SELECT knumv, kposn,
         MAX(IF(kschl = 'ZP&F', to_num(kbetr), NULL)) AS packing_forwarding,
         MAX(IF(kschl = 'ZCOM', to_num(kbetr) / 10, NULL)) AS zcom_percent,
         MAX(IF(kschl = 'EK02', to_num(kbetr), NULL)) AS ek02_calculated_cost,
         MAX(IF(kschl = 'ZZFP', to_num(kbetr), NULL)) AS advance_received
  FROM (
    SELECT knumv, kposn, kschl, kbetr FROM `{raw}.konv`
    WHERE kschl IN ('ZP&F', 'ZCOM', 'EK02', 'ZZFP') AND kinak = ''
    QUALIFY ROW_NUMBER() OVER (PARTITION BY knumv, kposn, kschl ORDER BY stunr DESC, zaehk DESC) = 1
  )
  GROUP BY 1, 2
),
billed AS (
  SELECT r.aubel AS vbeln, r.aupos AS posnr,
         SUM(to_num(r.fkimg)) AS billed_qty,
         MAX(to_date(k.fkdat)) AS last_billing_date
  FROM `{raw}.vbrp` r JOIN `{raw}.vbrk` k ON k.vbeln = r.vbeln
  WHERE k.vbtyp = 'M' AND k.fksto = ''
  GROUP BY 1, 2
),
release AS (
  SELECT j.objnr, t.txt04 AS release_code, t.txt30 AS release_status
  FROM `{raw}.jest` j
  JOIN `{raw}.jsto` s ON s.objnr = j.objnr AND s.obtyp = 'VBP'
  JOIN `{raw}.tj30t` t ON t.stsma = s.stsma AND t.estat = j.stat AND t.spras = 'E'
  WHERE j.inact = '' AND STARTS_WITH(j.stat, 'E') AND s.stsma = 'ZORD-REE'
),
lines AS (
  SELECT
    -- keys and order header
    p.vbeln AS sales_order, p.posnr AS item, e.etenr AS schedule_line,
    p.spart AS division_code, h.auart AS order_type, to_date(h.erdat) AS created_on,
    h.kunnr AS customer_id, c.name1 AS customer_name,
    -- material
    p.matnr AS material, COALESCE(mc.mrp_controller, m.dispo) AS mrp_controller, p.arktx AS description,
    ma.bismt AS old_material_no, ma.prdha AS product_hierarchy, ph.vtext AS product_hierarchy_text, p.matkl AS material_group,
    p.mvgr1 AS material_group_1, g1.bezei AS material_group_1_text,
    CASE p.mvgr1 WHEN '01' THEN 'R' WHEN '02' THEN 'N' END AS repeat_order,
    p.mvgr2 AS material_group_2, g2.bezei AS material_group_2_text,
    -- quantities and values
    to_num(e.wmeng) AS order_qty, p.vrkme AS unit,
    CASE WHEN u.gbsta = 'C' THEN 0
         ELSE COALESCE(to_num(b.omeng), GREATEST(to_num(e.wmeng) - COALESCE(x.billed_qty, 0), 0))
    END AS open_qty,
    rd.ready_qty,
    p.waerk AS doc_currency, h.waerk AS header_currency, to_num(p.netwr) AS net_value, to_num(p.mwsbp) AS tax_amount,
    to_num(COALESCE(ki.kursk, kh.kursk)) AS exchange_rate,
    SAFE_DIVIDE(to_num(p.netwr), to_num(p.kwmeng)) * to_num(COALESCE(ki.kursk, kh.kursk)) AS unit_value_inr,
    COALESCE(k.packing_forwarding, 0) AS packing_forwarding, COALESCE(k.zcom_percent, 0) AS zcom_percent,
    COALESCE(k.ek02_calculated_cost, 0) AS ek02_calculated_cost, COALESCE(k.advance_received, 0) AS advance_received,
    -- schedule line and dates
    e.ettyp AS schedule_type, to_date(h.vdatu) AS requested_delivery_date, to_date(e.edatu) AS customer_delivery_date,
    -- business data (VBKD: the item's row, else the header's)
    COALESCE(ki.kdgrp, kh.kdgrp) AS customer_group, COALESCE(ki.zterm, kh.zterm) AS payment_terms,
    COALESCE(ki.inco1, kh.inco1) AS incoterms, COALESCE(ki.inco2, kh.inco2) AS incoterms_place,
    COALESCE(ki.bstkd, kh.bstkd) AS customer_po, to_date(COALESCE(ki.bstdk, kh.bstdk)) AS customer_po_date,
    COALESCE(ki.ihrez, kh.ihrez) AS your_reference,
    -- customer
    c.kukla AS kam_code, kt.vtext AS kam, COALESCE(wi.kunnr, wh.kunnr) AS ship_to_id, sc.name1 AS ship_to_name, se.name1 AS sales_employee,
    h.kvgr1 AS customer_group_1, h.kvgr2 AS customer_group_2, h.kvgr3 AS customer_group_3, h.kvgr4 AS customer_group_4,
    h.kvgr5 AS customer_group_5, g5.bezei AS customer_group_5_text,
    -- status
    p.abgru AS rejection_reason, u.gbsta AS sap_overall_status, r.release_code, r.release_status,
    x.last_billing_date
  FROM `{raw}.vbap` p
  JOIN `{raw}.vbak` h ON h.vbeln = p.vbeln
  JOIN `{raw}.vbep` e ON e.vbeln = p.vbeln AND e.posnr = p.posnr
  JOIN `{raw}.vbup` u ON u.vbeln = p.vbeln AND u.posnr = p.posnr
  LEFT JOIN `{raw}.vbbe` b ON b.vbeln = e.vbeln AND b.posnr = e.posnr AND b.etenr = e.etenr
  LEFT JOIN `{raw}.vbkd` ki ON ki.vbeln = p.vbeln AND ki.posnr = p.posnr
  LEFT JOIN `{raw}.vbkd` kh ON kh.vbeln = p.vbeln AND kh.posnr = '000000'
  LEFT JOIN `{raw}.kna1` c ON c.kunnr = h.kunnr
  LEFT JOIN `{raw}.tkukt` kt ON kt.kukla = c.kukla AND kt.spras = 'E'
  LEFT JOIN marc_1 m ON m.matnr = p.matnr AND m.werks = p.werks
  LEFT JOIN mat_ctrl mc ON mc.material = p.matnr
  LEFT JOIN mara_1 ma ON ma.matnr = p.matnr
  LEFT JOIN `{raw}.t179t` ph ON ph.prodh = p.prodh AND p.prodh <> '' AND ph.spras = 'E'  -- blank: no text, as in R1
  LEFT JOIN `{raw}.tvm1t` g1 ON g1.mvgr1 = p.mvgr1 AND g1.spras = 'E'
  LEFT JOIN `{raw}.tvm2t` g2 ON g2.mvgr2 = p.mvgr2 AND g2.spras = 'E'
  LEFT JOIN `{raw}.tvv5t` g5 ON g5.kvgr5 = h.kvgr5 AND g5.spras = 'E'
  LEFT JOIN partner wi ON wi.vbeln = p.vbeln AND wi.posnr = p.posnr AND wi.parvw = 'WE'
  LEFT JOIN partner wh ON wh.vbeln = p.vbeln AND wh.posnr = '000000' AND wh.parvw = 'WE'
  LEFT JOIN `{raw}.kna1` sc ON sc.kunnr = COALESCE(wi.kunnr, wh.kunnr)
  LEFT JOIN partner zi ON zi.vbeln = p.vbeln AND zi.posnr = p.posnr AND zi.parvw = 'ZE'
  LEFT JOIN partner zh ON zh.vbeln = p.vbeln AND zh.posnr = '000000' AND zh.parvw = 'ZE'
  LEFT JOIN `{raw}.kna1` se ON se.kunnr = COALESCE(zi.kunnr, zh.kunnr)
  LEFT JOIN ready rd ON rd.vbeln = p.vbeln AND rd.posnr = p.posnr AND rd.matnr = p.matnr AND rd.bwkey = p.werks
  LEFT JOIN cond k ON k.knumv = h.knumv AND k.kposn = p.posnr
  LEFT JOIN release r ON r.objnr = p.objnr
  LEFT JOIN billed x ON x.vbeln = p.vbeln AND x.posnr = p.posnr
  WHERE to_num(e.wmeng) > 0
    AND p.abgru = ''
    AND h.vbtyp IN ('C', 'I')
    AND e.ettyp IN ('CP', 'CN', 'CD')  -- CD: the service orders' schedule lines (client, 1 Dec 2026)
)
SELECT l.*,
       ROUND(l.unit_value_inr * l.order_qty, 2) AS order_value_inr,
       ROUND(l.unit_value_inr * l.open_qty, 2) AS open_value_inr,  -- R1 "Total amt Rs"
       IF(l.sap_overall_status = 'C', l.last_billing_date, NULL) AS dispatch_date,  -- completed by SAP status (client)
       d.department
FROM lines l
LEFT JOIN `{core}.dim_department` d
  ON d.mrp_controller = l.mrp_controller AND (d.division_code IS NULL OR d.division_code = l.division_code)
