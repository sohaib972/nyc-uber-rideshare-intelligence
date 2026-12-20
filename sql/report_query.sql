-- Report Exhibit 2; run against the bundled DuckDB warehouse.
SELECT z.zone_name, SUM(f.trips) AS trips,
       SUM(f.wait_minutes_sum)
       / NULLIF(SUM(f.wait_observations), 0) AS mean_wait
FROM fact_zone_hour f
JOIN dim_date d ON f.date_key = d.date_key
JOIN dim_zone z ON f.pickup_zone_key = z.zone_key
WHERE f.provider_key = 'HV0003'
  AND d.calendar_date BETWEEN DATE '2024-12-01' AND DATE '2025-01-31'
GROUP BY z.zone_name HAVING SUM(f.wait_observations) >= 100
ORDER BY mean_wait DESC;
