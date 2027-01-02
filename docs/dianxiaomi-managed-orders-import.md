# 店小秘 full-managed JIT preparation-order import

## Source and verification boundary

The reported export path is `仓库/托管 > 速卖通全/半托管 > 备货管理`. The 13 header labels were checked in the authenticated UI. The fixture `tests/fixtures/dianxiaomi_jit_prep_order_sample.csv` has a UTF-8 BOM, the exact 13 headers, and one synthetic data row whose state is `待发货`. No actual seller export was uploaded, so native row values, field repetition, date meaning, and file encoding remain unvalidated.

The importer is deliberately bound to one identifier, `dianxiaomi-jit-prep-13col-v1`. It does not accept the earlier proposed 11-column template, the separate 18-column warehouse-picking export, or arbitrary 店小秘 exports. In particular, it reads `供货单价`; it does not reinterpret a warehouse export's `订单金额` as supply price.

This source path is a managed preparation-order list. The listed headers do not include an explicit full-managed/half-managed flag. Export only the intended full-managed JIT rows; the importer cannot independently distinguish full-managed from half-managed rows from these 13 columns.

## Upload from the ERP or a Dify workflow

On `/orders`, select the file under 店小秘全托管 JIT CSV and choose 导入 13 列 JIT CSV. To send the same file from an authenticated HTTP client such as a Dify workflow, use `POST /api/erp/orders/import/dianxiaomi-jit-prep-13col-v1` with the original file bytes as the request body and `Content-Type: text/csv; charset=utf-8`. Preserve the BOM. JSON and multipart wrappers will fail validation. The route uses the existing ERP authentication requirements.

The limits are 20 MiB and 25,000 data rows. A successful response reports created, updated and unchanged counts for both orders and items. HTTP 413 indicates an oversized upload. HTTP 422 indicates a rejected file. Both errors leave the database unchanged.

## Exact header and synthetic example

The importer accepts only a UTF-8-BOM CSV with this exact header order:

```text
备货单号,发货单号,店铺账号,收货仓库,发货仓库,商品编码,货品名称,货品数量,供货单价,创建时间,预计发货时间,最晚到仓时间,订单状态
```

The following example is synthetic and is included only to document the proposed value formats:

```text
PON2612313351205096,IOCN2612311048574912959084,XiHoGalore 3D Home Store,菜鸟AE威海003号优选仓,惠州仓库,3DESP32_0015_Orange,ESP32开发板外壳 3D打印桌面收纳盒,10,12.50,2026-12-31 08:57:00,2027-01-01 23:59:00,2027-01-09 23:59:00,待发货
```

The reported native status set is preserved without collapsing distinct workflow steps: `待接单` → `PENDING_ACCEPTANCE`, `待发货` → `PENDING_SHIP`, `待收货` → `WAITING_RECEIPT`, `部分收货` → `PARTIALLY_RECEIVED`, `已完成` → `COMPLETED`, `已取消` → `CANCELED`, and `已终止` → `TERMINATED`. In particular, `待接单` is not treated as already pending shipment, and `部分收货` is not mislabeled as fully received or merely in transit. Other states fail the entire file. Quantity must be a positive whole number; `供货单价` must be a non-negative decimal with at most four places and fit the existing `Numeric(10, 4)` column. Dates must use `YYYY-MM-DD HH:MM:SS`; timezone-naive values are interpreted in the ERP configured timezone (default `Asia/Shanghai`) and stored in UTC. `发货单号`, `收货仓库`, `发货仓库`, `预计发货时间`, and `最晚到仓时间` may be blank; when present, order-level values must agree across lines sharing one preparation order.

## Import mapping and behavior

- `备货单号` → `sales_orders.order_no` and the idempotency key.
- `店铺账号` → `sales_orders.store_name`; `订单类型` is set to `JIT` because this endpoint is only for the preparation-order list.
- `发货单号` → new `sales_orders.shipping_order_no`. It is not a carrier tracking number and is never copied into `tracking_number`.
- `收货仓库` / `发货仓库` → `receiving_warehouse` / `shipping_warehouse`.
- `创建时间` → `created_at`; `预计发货时间` → `estimated_ship_at`; `最晚到仓时间` → `deadline_at` (the countdown shown as the latest arrival deadline).
- `商品编码`, `货品名称`, `货品数量`, `供货单价` → `sales_order_items.sku`, `product_title`, `quantity`, and `supply_price`.
- There is no carrier-waybill field in this contract; existing `tracking_number` and `shipped_at` are left unchanged.

The whole CSV is parsed and checked before writes. Extra, missing, reordered, malformed, or duplicate headers; wrong column counts; invalid types/numbers/dates; unknown status values; repeated order-level data that conflicts across lines; duplicate order/SKU pairs; or a conflict with an existing non-JIT order or store all fail closed with no commit. One row means one item SKU per `备货单号`; repeated imports update the matching order and case-insensitive order/SKU line in place. Missing lines in a partial export are preserved and not deleted. The exact-header allowlist means additional buyer/recipient/address/phone columns are rejected.

Imported orders and their lines appear through the existing `/api/erp/orders/workbench` API and `/orders` page. The view shows preparation and shipping-order numbers separately, both warehouses, expected ship time, and latest arrival deadline. An imported price makes a matching, previously unpriced GSP line eligible for margin calculations. The CSV leaves the GSP fulfillment text and existing line cost snapshots intact. Ambiguous SKU matches and line totals outside the database precision reject the whole file.

Both 待接单 and 待发货 count toward pending JIT orders and mapped procurement demand. Only 待发货 counts toward pending shipment orders. The order list, summary, and finance export use the same status filters.

## Schema change

Migration `20270102_0033` follows the GSP revision `20270102_0032` and adds nullable `shipping_order_no`, `receiving_warehouse`, `shipping_warehouse`, and `estimated_ship_at` columns to `sales_orders`. Migration `20270102_0034` expands the status check constraint to preserve all seven reported states. Downgrade stops if any orders still use states that the earlier schema cannot represent. Downgrading past `0033` drops the four preparation fields.

## Direct API setup still needed

The official [店小秘 Open Platform guide](https://help.dianxiaomi.com/article/OpenPlatform/3553) says APIs can expose orders but puts endpoint details, signatures, and response examples in a password-protected reference visible through the account API-management page. Direct API sync remains disabled until the main account provides access to the method documentation, confirms full-managed JIT coverage and permissions, and an approved app and server-side credentials are configured. The existing `DIANXIAOMI_SERVICE_TOKEN` is only for the local worker handoff integration, not Open Platform access.

## Verification

Run `python -m pytest tests/test_dianxiaomi_jit_csv_import.py` to exercise parsing, transactional imports, ERP visibility and SQLite migration round trips with synthetic values. Before importing a real batch, check the file encoding, dates and order status values against a seller export.
