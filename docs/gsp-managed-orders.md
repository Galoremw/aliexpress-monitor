# GSP 全托管 JIT 订单同步

## 接入方式

全托管订单工作台通过项目现有的 Chrome 扩展和登录会话读取订单。登录 Cookie 继续由当前 Chrome 用户 profile 管理；扩展不会复制 Cookie 或 GSP Token 到 ERP、API 请求、数据库或 NAS。ERP 只保存 GSP 会话状态、订单字段和最近同步时间。

同步流程：

1. 在当前 Chrome 登录 `gsp.aliexpress.com` 或 `supply.aliexpress.com`。
2. 打开全托管 JIT 发货单或采购单列表，并等待列表加载。
3. 打开监控台 `#/orders`，点击「同步速卖通后台订单」。
4. 扩展读取当前 GSP / Supply 标签页的可见订单表，将订单和 SKU 明细提交到经监控台会话认证的 FastAPI。
5. API 按订单类型和订单号幂等更新订单；SKU 成本按 `commodity_products.sku` 精确匹配，取 `commodity_products.cost_price` 快照核算毛利。

如果没有打开 GSP / Supply 标签页，扩展会打开 GSP 首页并提示登录。登录过期、当前页不是订单列表或表格结构未识别时，工作台会显示重新登录或切换到订单列表的指引。

## 当前字段和边界

扩展从可见表头识别订单号、创建时间、JIT 承诺发货 / 揽收时限、店铺、商家 SKU、供货价、数量和履约状态。订单页采用分页时，每次同步当前页；切换分页后重复同步会按订单号合并更新。

页面上的倒计时会按采集时刻换算成截止时间，并同时保留原始倒计时文本。找不到本地 SKU 成本的明细保留为待匹配，不会假设为零成本。毛利率按 `(单件供货价 - 单件成本) / 单件供货价` 计算。

## NAS 与会话存储

NAS 运维文档记录了 `192.168.66.115` 上的 Backend、Frontend 和 PostgreSQL Compose 服务，但没有配置 GSP 登录 Cookie 的 NAS 共享目录。此集成复用运行扩展的 Chrome profile 登录态；即便 Chrome 在 NAS 局域网的采集电脑上运行，也不把浏览器会话文件复制到 NAS 共享目录。数据库中的 `managed_orders_sync_state` 只保存非秘密的连接健康状态和最后一次同步统计。

## 安装和验证

更新扩展到 `0.6.136`，或在 `chrome://extensions` 中重新加载仓库的 `extension/` 目录。升级后从已登录监控台标签页再次触发扩展上下文初始化，再打开 GSP 订单列表使用同步按钮。

目前没有可用于自动化验证的商家登录账号；端到端解析测试使用了模拟的可见订单表。若 GSP 页面表格没有常规 HTML 表格 / ARIA grid，页面会报告未识别，不会猜测或读取隐藏会话数据。
