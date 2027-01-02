# AliExpress full-managed orders and direct API access

## Current behavior

The ERP shares `sales_orders` and `sales_order_items` across the
[GSP/CSP browser sync](gsp-managed-orders.md) and the
[Dianxiaomi JIT CSV import](dianxiaomi-managed-orders-import.md). Both are
available on `/orders` and display their results through `/api/erp/orders/workbench`.
The browser sync uses `POST /api/managed-orders/sync`. The separate
`POST /api/erp/orders/sync` endpoint reports that direct Dianxiaomi Open
Platform access is unavailable (HTTP 503) and writes no orders.

## Official documentation reviewed

- The official AliExpress Open Platform reference for
  [`aliexpress.solution.order.get`](https://developer.alibaba.com/docs/api.htm?apiId=42270)
  calls it “Get Order List from AliExpress” and documents order IDs and item
  fields. The same page marks it as requiring authorization and “Jushita-only”,
  documents the legacy TOP gateway, and says the returned total excludes “SC
  orders”. It does not establish that this method returns the merchant's
  full-managed/Choice order type or define its settlement price for that type.
- The official [`aliexpress.trade.order.open.query`](https://developer.alibaba.com/docs/api.htm?apiId=50338)
  reference accepts buyer/order IDs and open-app fields. It has no seller-wide
  list or time-cursor inputs, so it is not a safe substitute for order sync.
- AliExpress's [Open Platform announcement](https://developer.alibaba.com/docs/doc.htm?articleId=121124&docType=1&source=search&treeId=556)
  says the new Open Platform launched and instructs developers to switch to
  `openservice.aliexpress.com`. The current new-platform reference for a
  full-managed/Choice seller-order method could not be verified from the
  accessible official docs.
- The official [seller authorization guide](https://developer.alibaba.com/docs/doc.htm?articleId=120687&docType=1&treeId=727)
  says seller order data requires seller authorization and an access token.
  The [API permission guide](https://developer.alibaba.com/docs/doc.htm?articleId=120676&docType=1&treeId=727)
  says the application's permission group must be active or separately
  approved.
- Alibaba's [Choice overview](https://www.alibabagroup.com/en-US/document-1696296090350911488)
  describes Choice as a fully entrusted business model, but it is not an API
  contract and does not establish order-method coverage.

## Setup needed before enabling sync

1. Obtain the current official Open Platform reference, visible to the owner's
   app/account, for listing and reading full-managed/Choice seller orders. It
   must state the method, endpoint/protocol, pagination and time cursor,
   status values, order/item identifiers, and seller settlement-price fields.
2. Confirm that the app can request the required order permission group and
   that the owner can authorize the seller account for it.
3. Confirm the permitted call location. The old order-list reference is marked
   Jushita-only; the current Render backend cannot be assumed to satisfy that
   requirement.
4. After those are confirmed, add server-side configuration for the exact
   current app credentials and seller authorization/token flow. No AliExpress
   credentials or order API configuration are currently present in this repo's
   settings or deployment templates.
5. Map only verified fields into the existing models. `order_id` can serve as
   `SalesOrder.order_no` only if the current reference confirms its stable
   uniqueness; item SKU/quantity, status, deadlines, and supply price need
   current field semantics. Do not infer a settlement price from a consumer
   sale amount. The existing upsert and visible workbench can then be reused.

These requirements concern the direct AliExpress Open Platform integration.
The existing browser sync and manual import can be used independently.
