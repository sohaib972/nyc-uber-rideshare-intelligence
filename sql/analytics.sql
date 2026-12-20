-- Run individual statements in DuckDB after python -m src.pipeline.
-- All counts refer to the supplied sample. Ratios are ratio-of-sums.
-- Q1: completed-trip service signals, with minimum sample size.
SELECT z.zone_name,COUNT(*) trips,AVG(t.wait_minutes) mean_wait_minutes,
       QUANTILE_CONT(t.wait_minutes,0.9) p90_wait_minutes
FROM fact_trip t JOIN dim_zone z ON t.pickup_zone_key=z.zone_key
WHERE provider_key='HV0003' GROUP BY 1 HAVING COUNT(wait_minutes)>=100
ORDER BY mean_wait_minutes DESC;

-- Q2: pay excludes tips and tolls. Engaged time is not online working time.
SELECT p.provider_name,COUNT(*) trips,AVG(driver_pay) pay_per_trip,
       SUM(driver_pay)/NULLIF(SUM(trip_miles),0) pay_per_mile,
       SUM(driver_pay)*3600/NULLIF(SUM(trip_time),0) pay_per_engaged_hour
FROM fact_trip t JOIN dim_provider p USING(provider_key) GROUP BY 1;

-- Q3: descriptive pre/post comparison, not a causal policy estimate.
-- Dec 8-Jan 4 and Jan 5-Feb 1 have equal weekday composition; sample ends Jan 31,
-- so use matched 21-day windows Dec 15-Jan 4 and Jan 5-Jan 25 instead.
SELECT CASE WHEN d.calendar_date < DATE '2025-01-05' THEN 'Before' ELSE 'After' END period,
       COUNT(*) trips,AVG(base_passenger_fare) mean_base_fare,
       AVG(driver_pay) mean_driver_pay,AVG(wait_minutes) mean_wait_minutes
FROM fact_trip JOIN dim_date d USING (date_key) WHERE provider_key='HV0003'
AND d.calendar_date BETWEEN DATE '2024-12-15' AND DATE '2025-01-25'
GROUP BY 1;

-- Q4: airport share by pickup zone; denominator is Uber+Lyft sampled trips.
SELECT z.zone_name,p.provider_name,COUNT(*) trips,
       100.0*COUNT(*)/SUM(COUNT(*)) OVER(PARTITION BY z.zone_name) share_pct
FROM fact_trip t JOIN dim_zone z ON pickup_zone_key=zone_key
JOIN dim_provider p USING(provider_key)
WHERE pickup_zone_key IN(1,132,138) GROUP BY 1,2;

-- Q5: daily citywide weather proxy, conditioned on completed Uber trips.
SELECT w.weather_type,COUNT(*) trips,AVG(wait_minutes) mean_wait_minutes
FROM fact_trip t JOIN dim_weather w USING(weather_key)
WHERE provider_key='HV0003' GROUP BY 1;

-- Q6: the three longest-wait zones inside each borough (window ranking).
-- Ratio-of-sums from the zone-hour fact; at least 100 valid waits per zone.
SELECT z.borough, z.zone_name, SUM(f.trips) AS trips,
       SUM(f.wait_minutes_sum) / SUM(f.wait_observations) AS mean_wait_minutes,
       RANK() OVER (PARTITION BY z.borough
                    ORDER BY SUM(f.wait_minutes_sum) / SUM(f.wait_observations) DESC) AS rank_in_borough
FROM fact_zone_hour f JOIN dim_zone z ON f.pickup_zone_key = z.zone_key
WHERE f.provider_key = 'HV0003' AND z.borough NOT IN ('Unknown', 'N/A')
GROUP BY 1, 2
HAVING SUM(f.wait_observations) >= 100
QUALIFY rank_in_borough <= 3
ORDER BY z.borough, rank_in_borough;

-- Q7: airports versus all other pickup zones by time of day (Uber).
-- Decision: when is an airport pickup trial most likely to shorten waits?
SELECT h.daypart,
       CASE WHEN f.pickup_zone_key IN (1, 132, 138) THEN 'Airports' ELSE 'Other zones' END AS zone_group,
       SUM(f.trips) AS trips,
       SUM(f.wait_minutes_sum) / SUM(f.wait_observations) AS mean_wait_minutes,
       SUM(f.driver_pay_sum) / SUM(f.trips) AS pay_per_trip
FROM fact_zone_hour f JOIN dim_hour h USING (hour_key)
WHERE f.provider_key = 'HV0003'
GROUP BY 1, 2
ORDER BY CASE h.daypart WHEN 'Overnight' THEN 1 WHEN 'Morning' THEN 2 WHEN 'Afternoon' THEN 3 ELSE 4 END, 2;

-- Q8: weekday versus weekend, peak versus off-peak hours (both providers).
-- Trips per day remove the unequal number of weekdays and weekend days.
SELECT p.provider_name,
       CASE WHEN d.weekend THEN 'Weekend' ELSE 'Weekday' END AS day_type,
       CASE WHEN h.peak_hour THEN 'Peak (7-9, 16-19)' ELSE 'Off-peak' END AS hour_type,
       SUM(f.trips) / COUNT(DISTINCT f.date_key) AS trips_per_day,
       SUM(f.wait_minutes_sum) / SUM(f.wait_observations) AS mean_wait_minutes,
       SUM(f.driver_pay_sum) * 3600 / SUM(f.seconds_sum) AS pay_per_engaged_hour
FROM fact_zone_hour f
JOIN dim_date d USING (date_key) JOIN dim_hour h USING (hour_key)
JOIN dim_provider p USING (provider_key)
GROUP BY 1, 2, 3
ORDER BY 1, 2, 3;

-- Q9: subtotals by borough and time of day with ROLLUP (Uber).
-- Rows with daypart = 'All dayparts' are borough subtotals; the last row is the city total.
SELECT COALESCE(z.borough, 'All boroughs') AS borough,
       COALESCE(h.daypart, 'All dayparts') AS daypart,
       SUM(f.trips) AS trips,
       SUM(f.wait_minutes_sum) / SUM(f.wait_observations) AS mean_wait_minutes,
       GROUPING(z.borough, h.daypart) AS subtotal_level
FROM fact_zone_hour f
JOIN dim_zone z ON f.pickup_zone_key = z.zone_key
JOIN dim_hour h USING (hour_key)
WHERE f.provider_key = 'HV0003' AND z.borough NOT IN ('Unknown', 'N/A')
GROUP BY ROLLUP (z.borough, h.daypart)
ORDER BY subtotal_level, borough, daypart;

-- Q10: Q3's before/after comparison, with and without public holidays.
-- The "before" window holds Christmas and New Year's Day, the "after" window MLK Day.
-- Per-day averages keep the comparison fair once holidays are removed.
SELECT version,
       CASE WHEN d.calendar_date < DATE '2025-01-05' THEN 'Before' ELSE 'After' END AS period,
       COUNT(DISTINCT d.date_key) AS days,
       SUM(f.trips) / COUNT(DISTINCT d.date_key) AS sampled_trips_per_day,
       SUM(f.driver_pay_sum) / SUM(f.trips) AS pay_per_trip,
       SUM(f.wait_minutes_sum) / SUM(f.wait_observations) AS mean_wait_minutes
FROM fact_zone_hour f JOIN dim_date d USING (date_key)
CROSS JOIN (VALUES ('All days'), ('Holidays excluded')) v(version)
WHERE f.provider_key = 'HV0003'
  AND d.calendar_date BETWEEN DATE '2024-12-15' AND DATE '2025-01-25'
  AND (version = 'All days' OR NOT d.is_holiday)
GROUP BY 1, 2
ORDER BY 1, period DESC;

-- Q11: zone-hours where waits run furthest above that zone's own average (Uber).
-- Decision: where and when extra driver supply would help most.
WITH zone_hour AS (
    SELECT f.pickup_zone_key, f.hour_key,
           SUM(f.wait_minutes_sum) AS wait_sum, SUM(f.wait_observations) AS waits
    FROM fact_zone_hour f WHERE f.provider_key = 'HV0003'
    GROUP BY 1, 2
)
SELECT z.zone_name, z.borough, hour_key, waits,
       wait_sum / waits AS mean_wait_minutes,
       SUM(wait_sum) OVER w / SUM(waits) OVER w AS zone_mean_wait_minutes,
       (wait_sum / waits) / (SUM(wait_sum) OVER w / SUM(waits) OVER w) AS ratio_to_zone_mean
FROM zone_hour JOIN dim_zone z ON pickup_zone_key = z.zone_key
WINDOW w AS (PARTITION BY pickup_zone_key)
QUALIFY waits >= 30 AND SUM(waits) OVER w >= 1000
ORDER BY ratio_to_zone_mean DESC
LIMIT 10;

-- Q12: sample versus full data, once python3 bigdata/run.py full has loaded
-- fact_zone_hour_full (Spark on HDFS, all 41.5M rows). Empty until then.
-- A 1% sample should hold about 1% of the trips with similar means.
SELECT p.provider_name,
       s.trips AS sample_trips, f.trips AS full_trips,
       100.0 * s.trips / f.trips AS sample_pct,
       s.wait AS sample_mean_wait, f.wait AS full_mean_wait,
       s.pay AS sample_pay_per_trip, f.pay AS full_pay_per_trip
FROM (SELECT provider_key, SUM(trips) trips, SUM(wait_minutes_sum) / SUM(wait_observations) wait,
             SUM(driver_pay_sum) / SUM(trips) pay
      FROM fact_zone_hour GROUP BY 1) s
JOIN (SELECT provider_key, SUM(trips) trips, SUM(wait_minutes_sum) / SUM(wait_observations) wait,
             SUM(driver_pay_sum) / SUM(trips) pay
      FROM fact_zone_hour_full GROUP BY 1) f USING (provider_key)
JOIN dim_provider p USING (provider_key)
ORDER BY 1;
