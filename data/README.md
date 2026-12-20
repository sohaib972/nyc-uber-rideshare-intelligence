# Data inventory and provenance

The bundled sample contains **real**, anonymized TLC trip records. It is not
synthetic trip data. See `sample_manifest.json` for source totals, seeds, probability
and scan times. `download_manifest.json` records official download URLs, SHA-256
checksums and sizes. The RAG corpus manifest lists document titles, official URLs and SHA-256 checksums.

| Directory | Contents |
|---|---|
| sample/ | Seeded 1% samples of December 2024 and January 2025; source file/row identities appended |
| reference/ | TLC zone lookup, original boundary ZIP, derived WGS84 GeoJSON; NOAA Central Park LCDv2 daily/hourly CSV source files |
| documents/ | Official TLC source snapshots and the corpus manifest |
| synthetic/ | Clearly labeled synthetic drivers, vehicles and online/offline sessions |
| raw/ | Optional full monthly downloads (about 1 GB); ignored by Git |

The exact sample has 415,152 rows. Cleaning removes 72 rows and retains 415,080.
Synthetic operational files contain 100 drivers, 120 vehicles and 4,027 sessions;
they are intentionally separate and should not be interpreted as linked to trips.

Sampling scans all 41,474,517 source rows using fixed 65,536-row batches and
filename-derived random seeds. A Bernoulli sample is not a stratified census:
small zone-hour cells may be absent or noisy. No row weights are used in the
dashboard; displayed trip counts are sampled counts. Adding months changes the
analysis period and requires rebuilding the warehouse and results.

Sources and attribution:

- NYC Taxi and Limousine Commission, TLC Trip Record Data and Taxi Zone resources:
  https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page
- NYC TLC, High Volume FHV Data Dictionary, March 18, 2025:
  https://www.nyc.gov/assets/tlc/downloads/pdf/data_dictionary_trip_records_hvfhs.pdf
- NYC TLC, Driver Pay: https://www.nyc.gov/site/tlc/about/driver-pay.page
- NOAA NCEI, Local Climatological Data Version 2, station USW00094728:
  https://www.ncei.noaa.gov/products/land-based-station/local-climatological-data

Retain agency attribution and consult source-site terms when redistributing data.
TLC notes that provider-submitted data may contain errors or omissions. Snapshots
were retrieved on December 2, 2026; this is not a promise of current regulation.
