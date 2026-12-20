CREATE TABLE dim_zone (
    zone_key INTEGER PRIMARY KEY,
    borough VARCHAR NOT NULL,
    zone_name VARCHAR NOT NULL,
    service_zone VARCHAR NOT NULL
);
CREATE TABLE dim_provider (
    provider_key VARCHAR PRIMARY KEY,
    provider_name VARCHAR NOT NULL UNIQUE
);
CREATE TABLE dim_hour (
    hour_key INTEGER PRIMARY KEY CHECK (hour_key BETWEEN 0 AND 23),
    peak_hour BOOLEAN NOT NULL,
    daypart VARCHAR NOT NULL
);
CREATE TABLE dim_date (
    date_key INTEGER PRIMARY KEY,
    calendar_date DATE NOT NULL UNIQUE,
    calendar_year INTEGER NOT NULL,
    calendar_month INTEGER NOT NULL,
    weekday INTEGER NOT NULL,
    weekend BOOLEAN NOT NULL,
    is_holiday BOOLEAN NOT NULL,
    holiday_name VARCHAR,
    is_cbd_launch BOOLEAN NOT NULL
);
CREATE TABLE dim_weather (
    weather_date DATE UNIQUE,
    temp_c DOUBLE,
    precip_mm DOUBLE,
    snow_mm DOUBLE,
    weather_type VARCHAR NOT NULL,
    weather_key INTEGER PRIMARY KEY,
    station VARCHAR NOT NULL,
    is_citywide_proxy BOOLEAN NOT NULL
);
CREATE TABLE fact_trip (
    trip_key VARCHAR PRIMARY KEY,
    source_file VARCHAR NOT NULL,
    source_row VARCHAR NOT NULL,
    date_key INTEGER NOT NULL REFERENCES dim_date(date_key),
    hour_key INTEGER NOT NULL REFERENCES dim_hour(hour_key),
    pickup_zone_key INTEGER NOT NULL REFERENCES dim_zone(zone_key),
    dropoff_zone_key INTEGER NOT NULL REFERENCES dim_zone(zone_key),
    provider_key VARCHAR NOT NULL REFERENCES dim_provider(provider_key),
    weather_key INTEGER NOT NULL REFERENCES dim_weather(weather_key),
    request_datetime TIMESTAMP,
    pickup_datetime TIMESTAMP NOT NULL,
    dropoff_datetime TIMESTAMP NOT NULL,
    trip_miles DOUBLE NOT NULL,
    trip_time BIGINT NOT NULL CHECK (trip_time > 0),
    base_passenger_fare DOUBLE NOT NULL,
    driver_pay DOUBLE NOT NULL,
    tips DOUBLE,
    tolls DOUBLE,
    bcf DOUBLE,
    sales_tax DOUBLE,
    congestion_surcharge DOUBLE,
    airport_fee DOUBLE,
    cbd_congestion_fee DOUBLE,
    wait_minutes DOUBLE,
    invalid_wait BOOLEAN NOT NULL,
    wav_request_flag VARCHAR,
    wav_match_flag VARCHAR,
    shared_request_flag VARCHAR,
    shared_match_flag VARCHAR
);
CREATE TABLE fact_zone_hour (
    date_key INTEGER NOT NULL REFERENCES dim_date(date_key),
    hour_key INTEGER NOT NULL REFERENCES dim_hour(hour_key),
    pickup_zone_key INTEGER NOT NULL REFERENCES dim_zone(zone_key),
    provider_key VARCHAR NOT NULL REFERENCES dim_provider(provider_key),
    trips BIGINT NOT NULL,
    wait_observations BIGINT NOT NULL,
    wait_minutes_sum DOUBLE,
    driver_pay_sum DOUBLE NOT NULL,
    base_fare_sum DOUBLE NOT NULL,
    miles_sum DOUBLE NOT NULL,
    seconds_sum HUGEINT NOT NULL,
    tips_sum DOUBLE,
    PRIMARY KEY (date_key, hour_key, pickup_zone_key, provider_key)
);
-- Same grain and dimensions as fact_zone_hour, but built by Spark from all
-- 41.5 million source rows (HDFS input) instead of the 1% sample. Loaded only
-- when build/full_zone_hour/ exists; see bigdata/run.py full and src/pipeline.py.
CREATE TABLE fact_zone_hour_full (
    date_key INTEGER NOT NULL REFERENCES dim_date(date_key),
    hour_key INTEGER NOT NULL REFERENCES dim_hour(hour_key),
    pickup_zone_key INTEGER NOT NULL REFERENCES dim_zone(zone_key),
    provider_key VARCHAR NOT NULL REFERENCES dim_provider(provider_key),
    trips BIGINT NOT NULL CHECK (trips > 0),
    wait_observations BIGINT NOT NULL,
    wait_minutes_sum DOUBLE,
    driver_pay_sum DOUBLE NOT NULL,
    base_fare_sum DOUBLE NOT NULL,
    miles_sum DOUBLE NOT NULL,
    seconds_sum HUGEINT NOT NULL,
    tips_sum DOUBLE,
    PRIMARY KEY (date_key, hour_key, pickup_zone_key, provider_key)
);
