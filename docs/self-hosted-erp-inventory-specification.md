# 自建轻量 3D 打印电商 ERP 进销存与商品中台设计规范

- **版本**：v1.0 (Based on Live Dianxiaomi Read-Only Inspection)
- **基准来源**：基于 2026-12-29 对店小秘在线后台（塘厦实体仓库、商品库 2737 件）的只读全景巡检
- **适用系统**：AliExpress Monitor / 私有电商中台（FastAPI + SQLite/Postgres + NAS 归档）
- **核心目标**：彻底摆脱店小秘按年付费成本、避免验证码断流与数据锁死，实现 3D 打印规格原生化与全托管高效履约。

---

## 1. 店小秘现有进销存模型深度拆解（巡检实测）

经 Ego 浏览器只读巡检店小秘（塘厦主仓库与商品库），提取其实际运作的核心业务模型：

### 1.1 仓库与仓位体系
- **实体仓库**：当前主仓库为“塘厦”（默认状态），负责全部实物入库与全托管出库发货。
- **分区与货架**：支持按分区（如 A区、B区）划分货架号（如 `A-01-02`），用于发货拣货快速定位。
- **库存总览指标**：
  - **库存总数**（当前实存总件数，如实测 2095 件）
  - **可用库存总数**（扣减已分配待发货占用后的真实可售数，如实测 1975 件）
  - **待发货占用**（全托管备货单或普通订单已锁定件数 = 120 件）
  - **采购在途**（已向 1688 采购或排产中、尚未入库的数量）
  - **库存总价值**（按采购成本单价加权累计，实测 ￥4336.2798）

### 1.2 商品库与 SKU 映射机制
- **商品分类与总量**：实测当前商品库共 2737 个 SKU（单品 2617、组合 120、异常 37）。
- **商品类型**：
  - `单品 SKU`：独立实物商品，如单个外壳或模型（对应实体库存 1:1）。
  - `组合 SKU`（以 `ZH` 前缀命名）：用于多格收纳、配件包或多颜色捆绑，扣减时自动扣除子 SKU。
  - `加工 SKU / 多变种 SKU`：用于组装件或多规格衍生。
- **状态流转**：在售、热销、新品、滞销、清仓、停售。
- **核心属性**：商品 SKU、商品中文名/英文名、参考进货价（￥）、净重（g）、包装尺寸（长×宽×高 cm）、供应商链接/信息。

---

## 2. 自建 ERP 的 3D 打印原生增强设计

店小秘无法原生支持 3D 打印资产与切片信息，自建系统将其深度整合：

| 模块 | 店小秘现有表现 | 自建 ERP 原生升级 |
| :--- | :--- | :--- |
| **3D 模型绑定** | 无此概念，只能存外部网盘 | **直接绑定 NAS UNC 路径**（`\\192.168.66.115\团队文件-Codex电商运营专用\<SKU>\`） |
| **耗材与切片** | 只能手动在备注打字 | **原生字段**：耗材类型（PLA/PETG/ABS/TPU）、切片净重（g）、打印时长（min） |
| **包装与核价** | 需人工对照 Excel 算包装重 | **自动联动**：根据模型尺寸自动推荐包装箱号（如 10号半），自动累加箱重与模型重计算总发货重 |
| **图片与水印** | 上传到店小秘图片空间易模糊 | **本地原图管理**：NAS 存储 6 张 1:1 加水印成品图与渲染图，AI 调取零延迟 |
| **版权与合规** | 无侵权档案关联 | **关联知产主档**：直接链接到 `sop/cases-tars-infringement.md` 及知产维权专区 |

---

## 3. 核心数据表结构设计（SQL Schema）

自建系统直接复用 `aliexpress-monitor` 的 SQLAlchemy / 数据库底座，新增以下核心实体：

### 3.1 仓库与仓位表 (`warehouses`, `warehouse_locations`)
```sql
CREATE TABLE warehouses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(64) NOT NULL UNIQUE,       -- 如：塘厦仓库
    code VARCHAR(32) NOT NULL UNIQUE,       -- 如：WH_TX
    address VARCHAR(255),
    manager VARCHAR(64),
    is_default BOOLEAN DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE warehouse_locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    zone_name VARCHAR(32) NOT NULL,         -- 分区：A区、成品区、耗材区
    shelf_code VARCHAR(32) NOT NULL,        -- 货架位：A-01-01
    UNIQUE(warehouse_id, shelf_code)
);
```

### 3.2 实体商品库与 3D 打印规格表 (`commodity_products`)
```sql
CREATE TABLE commodity_products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku VARCHAR(64) NOT NULL UNIQUE,        -- 统一 SKU，如 3DESP32_0018_N16R8
    title_cn VARCHAR(255) NOT NULL,
    title_en VARCHAR(255),
    sku_type VARCHAR(16) DEFAULT 'single',  -- single (单品), bundle (组合ZH), process (加工)
    category_name VARCHAR(64),
    status VARCHAR(16) DEFAULT 'active',    -- active (在售), slow (滞销), clearance (清仓), stop (停售)
    
    -- 财务与实物度量
    cost_price DECIMAL(10, 4) DEFAULT 0.0,  -- 采购成本 / 耗材成本 (CNY)
    net_weight_g DECIMAL(8, 2) DEFAULT 0.0, -- 模型净重 (g)
    length_cm DECIMAL(6, 2),
    width_cm DECIMAL(6, 2),
    height_cm DECIMAL(6, 2),
    
    -- 3D 打印原生字段
    material_type VARCHAR(32),              -- PLA, PETG, ABS, TPU
    slice_weight_g DECIMAL(8, 2),           -- 3MF 切片克重
    print_time_minutes INTEGER,             -- 打印耗时 (分钟)
    box_model VARCHAR(32),                  -- 匹配纸箱型，如 "10号半 (17.5*9.5*5.75cm)"
    packed_weight_kg DECIMAL(6, 3),         -- 建议申报包装总重
    
    -- 本地资产与 NAS 关联
    nas_dir_path VARCHAR(512),              -- 对应 NAS 目录 UNC 路径
    model_3mf_filename VARCHAR(128),        -- 3MF 文件名
    image_gallery_json TEXT,                -- 主图与实拍图文件列表
    
    -- 货源与合规
    source_type VARCHAR(32) DEFAULT 'mw',   -- mw (MakerWorld自研), 1688 (外部采购)
    source_url VARCHAR(512),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### 3.3 仓库进销存实存表 (`inventory_stocks`)
```sql
CREATE TABLE inventory_stocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    product_id INTEGER NOT NULL REFERENCES commodity_products(id),
    location_id INTEGER REFERENCES warehouse_locations(id),
    
    quantity_total INTEGER NOT NULL DEFAULT 0,    -- 在库总库存 (实物总数)
    quantity_reserved INTEGER NOT NULL DEFAULT 0, -- 待发占用库存 (备货中)
    quantity_available INTEGER NOT NULL DEFAULT 0,-- 可用库存 = total - reserved
    quantity_in_transit INTEGER NOT NULL DEFAULT 0,-- 采购/排产在途
    
    min_safety_stock INTEGER DEFAULT 5,           -- 安全库存下限 (触发补货警报)
    max_stock_limit INTEGER DEFAULT 100,          -- 积压预警上限
    
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(warehouse_id, product_id)
);
```

### 3.4 出入库流水台账 (`inventory_transactions`)
```sql
CREATE TABLE inventory_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES commodity_products(id),
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    transaction_type VARCHAR(32) NOT NULL, -- in_production (3D打印入库), in_purchase (采购入库),
                                           -- out_order (全托管发货出库), out_loss (报损),
                                           -- adjust_stocktake (盘点调整)
    quantity_change INTEGER NOT NULL,      -- 变动数量 (+/-)
    before_quantity INTEGER NOT NULL,
    after_quantity INTEGER NOT NULL,
    unit_cost DECIMAL(10, 4),
    reference_order_no VARCHAR(64),        -- 关联单号 (速卖通备货单号 / 打印批次号)
    note TEXT,
    operator VARCHAR(64) DEFAULT 'AI_Bot',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

---

## 4. 实施与去店小秘化三步走方案

### 第一步：初始化本地数据底座（0 软件成本）
1. 在当前 `aliexpress-monitor` 项目中执行数据迁移，建立上述 4 张核心进销存表。
2. 批量将目前已归档到 NAS 的 15 款核心 3D 模型（如 ESP32 外壳、书立、充电盒等）及已导出的店小秘商品清单导入到本地数据库。

### 第二步：刊登上架与库存扣减自动化
1. **上架**：Bot（Codex 3D运营 / DS运营）从本地数据库读取核验好的标题、描述与 NAS 原图，直接在速卖通商家后台保存草稿。
2. **履约**：全托管生成备货单时，在本地系统创建一条出库事务（`out_order`），扣减在库库存并锁定货架位。

### 第三步：正式停用并下线店小秘
1. 本地库存清单与流水完全对账无误后，停止店小秘订阅付费。
2. 所有选品、定价、3D模型规格、原图素材及进销存数据 100% 留存在本地电脑与 NAS，杜绝任何外部卡手限制。