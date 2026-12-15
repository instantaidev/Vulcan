-- Invoice lines with their sales order item since 1 April of last financial year: the efficiency formula
-- (I - C + U) / T needs C, the invoice value of stock that was already ready before the month (client, 4 Dec 2026).
CREATE OR REPLACE VIEW `{mart}.v_billing_items` AS
WITH w AS (
  SELECT DATE(IF(EXTRACT(MONTH FROM CURRENT_DATE('Asia/Kolkata')) >= 4,
                 EXTRACT(YEAR FROM CURRENT_DATE('Asia/Kolkata')) - 1,
                 EXTRACT(YEAR FROM CURRENT_DATE('Asia/Kolkata')) - 2), 4, 1) AS fy_start
)
SELECT f.department, f.customer_id, f.sales_order, f.sales_order_item, f.billing_date,
       SUM(f.billed_qty) AS billed_qty, SUM(f.total_basic_inr) AS total_basic_inr, SUM(f.net_value_inr) AS net_value_inr
FROM `{core}.fct_billing_line` f, w
WHERE f.department IS NOT NULL AND f.billing_date >= w.fy_start AND f.sales_order IS NOT NULL AND f.sales_order != ''
GROUP BY f.department, f.customer_id, f.sales_order, f.sales_order_item, f.billing_date
