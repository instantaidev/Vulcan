-- Sales per department and billing day since 1 April of last financial year (the Sales Summary compares with the same days last year).
CREATE OR REPLACE VIEW `{mart}.v_sales_daily` AS
WITH w AS (
  SELECT DATE(IF(EXTRACT(MONTH FROM CURRENT_DATE('Asia/Kolkata')) >= 4,
                 EXTRACT(YEAR FROM CURRENT_DATE('Asia/Kolkata')) - 1,
                 EXTRACT(YEAR FROM CURRENT_DATE('Asia/Kolkata')) - 2), 4, 1) AS fy_start
)
SELECT f.department, f.billing_date,
       SUM(f.total_basic_inr) AS total_basic_inr, SUM(f.net_value_inr) AS net_value_inr
FROM `{core}.fct_billing_line` f, w
WHERE f.department IS NOT NULL AND f.billing_date >= w.fy_start
GROUP BY f.department, f.billing_date
