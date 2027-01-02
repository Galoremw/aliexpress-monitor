# GSP / CSP 全托管 JIT 订单同步

## 接入方式

全托管订单工作台通过项目现有的 Chrome 扩展和登录会话读取订单。登录 Cookie 继续由当前 Chrome 用户 profile 管理；扩展不会复制 Cookie 或 GSP/CSP Token 到 ERP、API 请求、数据库或 NAS。ERP 只保存会话健康状态、订单字段和最近同步时间。

同步流程：

1. 在当前 Chrome 登录 `csp.aliexpress.com`、`gsp.aliexpress.com` 或 `supply.aliexpress.com`。
2. 打开全托管 JIT 备货单（`csp.aliexpress.com/m_apps/ascp/aechoice.purchase_jit_order_list`，实际列表渲染在 `dchain-web.aliexpress.com` iframe 中）或采购单列表，并等待列表加载。
3. 打开监控台 `/erp/orders`，点击「同步速卖通后台订单」。
4. 扩展向所有匹配的卖家后台 frame（含 `dchain-web.aliexpress.com` iframe）注入 `gsp_orders_bridge.js`，读取可见订单表并从顶层页头补齐店铺名，将订单和 SKU 明细提交到经监控台会话认证的 FastAPI `/api/managed-orders/sync`。
5. API 按订单号幂等写入标准 `sales_orders` / `sales_order_items` 表；SKU 成本按 `commodity_products.sku` 归一化匹配，取 `commodity_products.cost_price` 快照核算毛利。

如果没有打开 GSP / Supply / CSP 标签页，扩展会打开后台首页并提示登录。登录过期、当前页不是订单列表或表格结构未识别时，工作台会显示重新登录或切换到订单列表的指引。

## 当前字段和边界

扩展兼容标准 HTML `<table>`、ARIA grid 以及阿里 Fusion Design 分离式表头/表体表格（`.next-table-header` + `.next-table-body`），自动识别交易单号、入库单号（作为子行去重标识）、货品编码（优先读取 `aria-label` 获取未截断的完整 SKU）、件数、创建时间、期望到仓时间、倒计时、店铺与履约状态，并支持多页翻页抓取。

当后台页面不展示供货价时，明细记录 `supply_price_known = false`，页面显示「供货价未知」，汇总毛利和毛利率不会用 0 供货价伪造负毛利。

## NAS 与会话存储

NAS 运维文档记录了 `192.168.66.115` 上的 Backend、Frontend 和 PostgreSQL Compose 服务，没有配置 GSP/CSP 登录 Cookie 的 NAS 共享目录。此集成复用运行扩展的浏览器 profile 登录态；数据库中的 `managed_orders_sync_state` 只保存非秘密的连接健康状态和最后一次同步统计。

## 安装和验证

更新扩展到 `0.6.136`，或在 `chrome://extensions` 中重新加载仓库的 `extension/` 目录。升级后刷新已登录监控台与 `csp.aliexpress.com` 标签页，即可点击同步按钮。
