-- The app's window on orders: lines with a department that are open in SAP (status not C, the client's rule), or were
-- billed since 1 April of last financial year.
CREATE OR REPLACE VIEW `{mart}.v_order_lines` AS
WITH w AS (
  SELECT DATE(IF(EXTRACT(MONTH FROM CURRENT_DATE('Asia/Kolkata')) >= 4,
                 EXTRACT(YEAR FROM CURRENT_DATE('Asia/Kolkata')) - 1,
                 EXTRACT(YEAR FROM CURRENT_DATE('Asia/Kolkata')) - 2), 4, 1) AS fy_start
)
SELECT f.*
FROM `{core}.fct_order_line` f, w
WHERE f.department IS NOT NULL
  AND (f.sap_overall_status <> 'C' OR f.last_billing_date >= w.fy_start)
