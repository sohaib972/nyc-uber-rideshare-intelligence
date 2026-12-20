-- Operational RDBMS (third normal form). init_backends.py creates the database,
-- rebuilds the reference and fleet tables from the bundled files on every load,
-- and appends one row per warehouse load to etl_runs.
-- Drivers and vehicles are synthetic. No public trip record is linked to them.

CREATE TABLE IF NOT EXISTS boroughs (
    borough VARCHAR(40) PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS zones (
    zone_id INT PRIMARY KEY,
    borough VARCHAR(40) NOT NULL,
    zone_name VARCHAR(160) NOT NULL,
    service_zone VARCHAR(80),
    FOREIGN KEY (borough) REFERENCES boroughs (borough)
);

-- High-volume licensees that appear in the trip files (HV0003 Uber, HV0005 Lyft).
CREATE TABLE IF NOT EXISTS providers (
    provider_key VARCHAR(8) PRIMARY KEY,
    provider_name VARCHAR(40) NOT NULL UNIQUE
);

-- Dispatching bases seen in the public trip sample, each licensed to one provider.
CREATE TABLE IF NOT EXISTS bases (
    base_id VARCHAR(16) PRIMARY KEY,
    provider_key VARCHAR(8) NOT NULL,
    sample_trips INT NOT NULL CHECK (sample_trips >= 0),
    source VARCHAR(200) NOT NULL,
    FOREIGN KEY (provider_key) REFERENCES providers (provider_key)
);

CREATE TABLE IF NOT EXISTS drivers (
    driver_id VARCHAR(40) PRIMARY KEY,
    license_status VARCHAR(40) NOT NULL,
    home_borough VARCHAR(40) NOT NULL,
    schedule ENUM('morning', 'evening') NOT NULL,
    attendance_probability DECIMAL(3, 2) NOT NULL CHECK (attendance_probability BETWEEN 0 AND 1),
    is_synthetic BOOLEAN NOT NULL CHECK (is_synthetic = 1),
    FOREIGN KEY (home_borough) REFERENCES boroughs (borough)
);

CREATE TABLE IF NOT EXISTS vehicles (
    vehicle_id VARCHAR(40) PRIMARY KEY,
    is_accessible BOOLEAN NOT NULL,
    model_year SMALLINT NOT NULL CHECK (model_year BETWEEN 2000 AND 2030),
    powertrain ENUM('hybrid', 'electric', 'gasoline') NOT NULL,
    body_style ENUM('sedan', 'SUV', 'minivan') NOT NULL,
    is_synthetic BOOLEAN NOT NULL CHECK (is_synthetic = 1)
);

-- Each driver has one primary and one reserve vehicle; reserve vehicles are shared.
-- first_session/last_session/sessions come from the MongoDB session documents,
-- so the dates record when the assignment was actually used.
CREATE TABLE IF NOT EXISTS assignments (
    driver_id VARCHAR(40) NOT NULL,
    role ENUM('primary', 'reserve') NOT NULL,
    vehicle_id VARCHAR(40) NOT NULL,
    first_session DATE NULL,
    last_session DATE NULL,
    sessions INT NOT NULL DEFAULT 0 CHECK (sessions >= 0),
    PRIMARY KEY (driver_id, role),
    FOREIGN KEY (driver_id) REFERENCES drivers (driver_id),
    FOREIGN KEY (vehicle_id) REFERENCES vehicles (vehicle_id),
    CHECK (last_session IS NULL OR last_session >= first_session),
    INDEX assignments_by_vehicle (vehicle_id)
);

-- One row per warehouse load; never overwritten.
CREATE TABLE IF NOT EXISTS etl_runs (
    run_id VARCHAR(64) PRIMARY KEY,
    scope VARCHAR(20),
    input_rows BIGINT NOT NULL,
    accepted_rows BIGINT NOT NULL,
    zone_hour_source VARCHAR(10),
    full_rollup_trips BIGINT NULL,
    warehouse_seconds DECIMAL(10, 2),
    completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CHECK (accepted_rows <= input_rows)
);
