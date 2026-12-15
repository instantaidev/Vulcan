-- Built by app.pipeline: one row per billing item of valid, uncancelled invoices, values in rupees. Credit notes
-- (VBTYP 'O', e.g. returns RE) are included with negative quantity and values, so they reduce sales (client, 1 Dec 2026).
CREATE TEMP FUNCTION to_num(x STRING) AS (
  IF(ENDS_WITH(x, '-'), -SAFE_CAST(RTRIM(x, '-') AS NUMERIC), SAFE_CAST(x AS NUMERIC)));

CREATE OR REPLACE TABLE `{core}.fct_billing_line__staging`
PARTITION BY DATE_TRUNC(billing_date, MONTH)
CLUSTER BY division_code, customer_id AS
WITH marc_1 AS (
  SELECT matnr, werks, dispo FROM `{raw}.marc`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY matnr, werks ORDER BY dispo) = 1
),
mat_ctrl AS ({material_controllers}),  -- our own MRP controller for some materials (planning.yaml material_controller_map)
basic AS (
  SELECT knumv, kposn, SUM(to_num(kwert)) AS basic_value
  FROM `{raw}.konv`
  WHERE kschl = 'ZR00' AND kinak = ''
  GROUP BY 1, 2
)
SELECT k.vbeln AS billing_doc, r.posnr AS billing_item, k.vbtyp AS billing_category,
       SAFE.PARSE_DATE('%Y%m%d', k.fkdat) AS billing_date, k.fkart AS billing_type,
       r.aubel AS sales_order, r.aupos AS sales_order_item,
       r.spart AS division_code, COALESCE(mc.mrp_controller, m.dispo) AS mrp_controller,
       k.kunag AS customer_id, c.name1 AS customer_name, r.matnr AS material,
       IF(k.vbtyp = 'O', -1, 1) * to_num(r.fkimg) AS billed_qty, IF(k.vbtyp = 'O', -1, 1) * to_num(r.netwr) AS net_value_doc,
       k.waerk AS doc_currency,
       to_num(k.kurrf) AS exchange_rate,
       ROUND(IF(k.vbtyp = 'O', -1, 1) * to_num(r.netwr) * to_num(k.kurrf), 2) AS net_value_inr,
       ROUND(IF(k.vbtyp = 'O', -1, 1) * COALESCE(b.basic_value, 0) * to_num(k.kurrf), 2) AS total_basic_inr,
       d.department
FROM `{raw}.vbrp` r
JOIN `{raw}.vbrk` k ON k.vbeln = r.vbeln
LEFT JOIN `{raw}.kna1` c ON c.kunnr = k.kunag
LEFT JOIN marc_1 m ON m.matnr = r.matnr AND m.werks = r.werks
LEFT JOIN mat_ctrl mc ON mc.material = r.matnr
LEFT JOIN basic b ON b.knumv = k.knumv AND b.kposn = r.posnr
LEFT JOIN `{core}.dim_department` d
  ON d.mrp_controller = COALESCE(mc.mrp_controller, m.dispo) AND (d.division_code IS NULL OR d.division_code = r.spart)
WHERE k.vbtyp IN ('M', 'O') AND k.fksto = ''  -- invoices and credit notes
  AND k.fkart NOT IN ({excluded_billing_types})  -- not sales: FOC, captive, asset invoices (planning.yaml)
