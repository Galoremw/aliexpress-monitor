# Dianxiaomi to ERP SKU and stock reconciliation

**Source snapshot:** `data/exports_dianxiaomi_20261230/`. The four CSV/XLSX pairs have matching headers, rows, and cells: 2,617 single catalog, 175 bundle catalog, 1,638 single stock, and 88 bundle stock records. The workbook core properties put the snapshot at **2026-12-29 21:15:18 UTC**; at the repair transaction it was 82,753 seconds old (about 22h 59m). The 4,534-row report is [dianxiaomi_erp_reconciliation_20261230.csv](dianxiaomi_erp_reconciliation_20261230.csv); it preserves source/ERP SKU casing and stock quantities, and excludes product names, supplier/customer fields, URLs, and order details. `erp_comparison_status` is the pre-repair comparison; `repair_outcome` and `post_repair_status` record the verified result.

## Production comparison and repair

The authorized `monitor-nas` Docker context provided a read-only production PostgreSQL path. Queries ran in read-only transactions before repair. The target is warehouse **id 3 / `WH_TX`** (default); Alembic is `20261231_0029`. Before repair, production had 2,711 catalog rows and 163 total inventory rows, all 163 in WH_TX (1,076 total / 1,013 available / 63 reserved).

All 2,697 accepted source catalog SKUs were present with exact casing and product type. There were no missing accepted catalog rows, accepted SKU case-normalization conflicts, type conflicts, or accepted stock quantity conflicts. Fourteen ERP-only catalog SKUs remain outside the available source export; two have ERP stock rows, `3DESP32_0015_Orange` and `3DPCBORG_0001_White`.

Of 1,675 accepted source stock rows, 161 already matched. The exact additive preview found 1,514 missing rows: 1,318 explicit zeros and 196 nonzero records. Their source quantities sum to 1,421 total / 1,352 available / 69 reserved. No existing inventory row was updated, no catalog row was inserted, and no ERP-only row was removed. The 95 bundle catalog rows in 40 conflicting source SKU groups and 51 invalid/excluded stock rows were left untouched.

The preview is recorded in [dianxiaomi_erp_database_dry_run_20261231.json](dianxiaomi_erp_database_dry_run_20261231.json). Its review hash is `edb8bb47cdf7d44bd39ca9bd8aad9398eafee45d9ceb4e9d550b20cbefaa14c6`. Before commit, production migration, warehouse, catalog count/hash, stock count/hash, exact source-file hashes, action rows, and the preview hash were rechecked. The repair ran in one serializable transaction with catalog/stock/warehouse locks, insert-only `ON CONFLICT DO NOTHING`, exact-casing/type and quantity guards, post-insert checks, and automatic rollback on any mismatch.

After commit, a separate read-only comparison confirmed all 2,697 accepted source products and all 1,675 accepted source stock rows exactly present, with zero case-fold collision groups and zero quantity conflicts. WH_TX now has **1,677 stock rows** totaling **2,497 / 2,365 / 132** (total / available / reserved). Migration remains `20261231_0029`; catalog count remains 2,711. The post-repair stock hash is `e0cfa557a187ecdac3e7c35550caf547`.

The observed lookup bug was case-sensitive exact SKU matching. The missing TARS WH_TX rows were absent stock records; the comparison found no existing source quantity conflicts. This does not establish an automated sync failure. PR #8 changes the lookup to case-insensitive exact matching and adds the guarded import path.

## TARS rows

The case-insensitive database lookup returns 12 single catalog rows. Six now have a WH_TX stock row, matching the source: five zero rows and one nonzero row. The other six have no accepted source stock record, or have a source row excluded as invalid; no quantity was inferred for them.

| Exact SKU | Source stock | ERP before | ERP after | Repair result |
| --- | --- | --- | --- | --- |
| `TARS-1SET-Silver` | no stock row | no stock row | no stock row | unchanged; source quantity absent |
| `TARS-01-Grey` | no stock row | no stock row | no stock row | unchanged; source quantity absent |
| `TARS-1SET-Grey` | no stock row | no stock row | no stock row | unchanged; source quantity absent |
| `TARS2_Grey` | 0 / 0 / 0 | no stock row | 0 / 0 / 0 | inserted |
| `TARS2_Silver` | no stock row | no stock row | no stock row | unchanged; source quantity absent |
| `TARS2_Base` | 0 / 0 / 0 | no stock row | 0 / 0 / 0 | inserted |
| `TARS2_4X_Silver` | 0 / 0 / 0 | no stock row | 0 / 0 / 0 | inserted |
| `TARS2_4X_Grey` | 0 / 0 / 0 | no stock row | 0 / 0 / 0 | inserted |
| `TARS-4X-larger-Grey` | 0 / 0 / 0 | no stock row | 0 / 0 / 0 | inserted |
| `TARS-4X-larger-Silver` | no stock row | no stock row | no stock row | unchanged; source quantity absent |
| `TARS-Grey 1Pc` | 12 / 0 / 12 | no stock row | 12 / 0 / 12 | inserted |
| `TARS-Silver 1Pc` | -1 / 0 / -1; invalid | no stock row | no stock row | excluded; negative source quantity |

Quantities in this table are total / reserved / available. The `3DTARS-1set` bundle has conflicting catalog rows and remains excluded.

## Backup and rollback

A fresh encrypted production dump was made immediately before repair and restored into a temporary PostgreSQL container on tmpfs. The restore had migration `20261231_0029` and matching pre-repair product/stock hashes. The archive was authenticated after encryption and copied to both the local backup directory and the Quark backup directory. Backup SHA-256: `13ce4de8f79807cddc5f0bbb2f5640712b2aba62e4009872ee27605da0f6219f`.

A row-scoped rollback SQL file is stored at `%LOCALAPPDATA%/AliExpressMonitor/work/dianxiaomi_wh_tx_rollback_2026-12-31.sql`. It deletes only the exact imported rows if all source quantities and default fields still match, and aborts as a whole if any imported row has since changed. The forward insert and rollback were both exercised on a temporary restore; rollback returned the exact pre-repair inventory count and hash.

## Coverage limits and exclusions

The export has no pagination metadata or independent server-side row totals, so matching CSV/XLSX pairs cannot prove complete Dianxiaomi account coverage. Stock row update timestamps range from 2026-02-28 to 2026-12-29 for singles and through 2026-12-21 for bundles. The repair used only accepted, balanced, nonnegative stock rows from the fresh export and did not update existing quantities, delete ERP-only records, edit Dianxiaomi, or run a sync. Catalog entries without accepted stock rows and invalid/conflicting rows remain unresolved rather than receiving guessed quantities.

## Code and PR

PR #8 contains the case-insensitive exact-SKU lookup/search fix, source-casing-preserving reconciliation, guarded idempotent insert-only import path, and regression tests. The production repair did not merge, deploy, or trigger that code; the PR remains open.
