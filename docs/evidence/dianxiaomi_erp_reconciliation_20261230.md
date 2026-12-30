# Dianxiaomi to ERP SKU and stock reconciliation

**Snapshot:** exports found in `data/exports_dianxiaomi_20261230/`; files were last modified at 2026-12-30 17:27:42 UTC. CSV and XLSX pairs have matching headers, rows, and cell contents. The complete row-level source report is [dianxiaomi_erp_reconciliation_20261230.csv](dianxiaomi_erp_reconciliation_20261230.csv) and excludes product names, supplier data, customer data, URLs, and order fields.

## Comparison status

The configured ERP target is the local PostgreSQL database `monitor` on `localhost:5432`. A read-only connection was refused, so no ERP rows, warehouse identity, live backup, or post-import counts could be verified. The CSV marks every row `not_compared_database_unavailable`; it does not label any SKU as missing from ERP. A live write was not attempted.

The offline source parser maps the exported warehouse label to warehouse id 3 / code `WH_TX`. That target mapping is present in code, but the target warehouse could not be confirmed in the database. No source pagination metadata or independent export control total is included, so row-count consistency between CSV/XLSX cannot prove complete Dianxiaomi coverage.

## Export coverage and freshness

- Catalog: 2,617 single SKU rows and 175 bundle rows representing 120 unique bundle SKUs; 40 bundle SKU groups have conflicting source compositions/fields, leaving 80 unambiguous bundles.
- Stock: 1,638 single SKU rows and 88 bundle SKU rows. The offline importer accepts 1,619 single and 56 bundle stock rows; 19 single rows have negative quantities, 31 bundle rows belong to conflicted catalog SKUs, and one bundle row is negative/unbalanced.
- Single stock source totals are 2,095 total / 1,975 available / 120 reserved. Bundle source totals are 353 / 344 / 6 and include one balance mismatch. Bundle exports do not provide in-transit fields.
- The files have a Dec 30 filesystem timestamp, but the exports have no authoritative generated-at marker. Row-level stock update times range from 2026-02-28 to 2026-12-29 for singles and end on 2026-12-21 for bundles. The file timestamp therefore does not establish current coverage or current per-SKU state.
- 1,062 accepted catalog SKUs have no accepted stock row in the import plan. This includes absent source stock rows and source rows excluded by validation; it is not an ERP missing-stock count.

## TARS source rows

Quantities are `total / reserved / available`. A missing source stock row is distinct from an explicit zero quantity. All rows remain un-compared with ERP.

| Exact SKU | Type | Catalog line(s) | Stock line(s) | Stock row last updated | Source finding |
| --- | --- | ---: | ---: | --- | --- |
| `TARS-1SET-Silver` | SINGLE | 122 | no row | not available | no stock source row; catalog row present |
| `TARS-01-Grey` | SINGLE | 123 | no row | not available | no stock source row; catalog row present |
| `TARS-1SET-Grey` | SINGLE | 124 | no row | not available | no stock source row; catalog row present |
| `TARS2_Grey` | SINGLE | 334 | 23 | 2026-12-06 14:42:08 | 0/0/0 (zero); catalog row present |
| `TARS2_Silver` | SINGLE | 335 | no row | not available | no stock source row; catalog row present |
| `TARS2_Base` | SINGLE | 336 | 24 | 2026-12-06 14:42:08 | 0/0/0 (zero); catalog row present |
| `TARS2_4X_Silver` | SINGLE | 395 | 83 | 2026-12-06 14:41:42 | 0/0/0 (zero); catalog row present |
| `TARS2_4X_Grey` | SINGLE | 396 | 84 | 2026-12-06 14:41:42 | 0/0/0 (zero); catalog row present |
| `TARS-4X-larger-Grey` | SINGLE | 509 | 10 | 2026-12-14 12:12:52 | 0/0/0 (zero); catalog row present |
| `TARS-4X-larger-Silver` | SINGLE | 510 | no row | not available | no stock source row; catalog row present |
| `TARS-Grey 1Pc` | SINGLE | 2480 | 1519 | 2026-12-18 18:26:21 | 12/0/12 (nonzero); catalog row present |
| `TARS-Silver 1Pc` | SINGLE | 2481 | 1520 | 2026-12-29 14:23:39 | -1/0/-1 (invalid_negative); excluded: invalid_single_stock; catalog row present |
| `3DTARS-1set` | BUNDLE | 11, 12 | no row | not available | no stock source row; catalog conflict |

`TARS-Silver 1Pc` is the only TARS single SKU in these exports with negative stock (`-1 / 0 / -1`); the importer excludes it because the target schema requires non-negative quantities. `TARS-Grey 1Pc` reports `12 / 0 / 12` (stock row last updated 2026-12-18 18:26:21). `TARS-Silver 1Pc` was last updated 2026-12-29 14:23:39. Five TARS SKUs have explicit zero rows, several have no row in the stock export, and `3DTARS-1set` has two conflicting bundle catalog rows. These source facts do not establish the corresponding ERP state.

No case-only SKU collision was found in the available source rows. Database-side case-normalization collisions remain unknown until the ERP database is reachable.

## Code changes

Exact SKU lookup now ignores letter case while returning the stored source casing. Source import diagnostics compare SKU codes case-insensitively and preserve exact identifiers; case-only catalog/stock conflicts are excluded. The new database preview reports row-level catalog/stock states and a review hash. Commit mode now requires an explicit warehouse code, recent source and backup timestamps, source-authority and rollback confirmations, and the reviewed preview hash; it inserts only missing records in a single transaction and refuses unresolved database conflicts.
