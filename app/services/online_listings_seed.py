"""Idempotent sample inventory for the first visit to the online listings board."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import OnlineListing, utcnow


ONLINE_LISTING_STORES = (
    "Galore 3D Home Store",
    "Rookie Exquisite Store Store",
    "XiHoGalore 3D Home Store",
    "YFshangmao1 Store",
    "0413Rookie Exquisite Store",
)

ONLINE_LISTING_STATUS_COUNTS = {
    "SELLING": 162,
    "PENDING": 0,
    "AUDITING": 0,
    "REJECTED": 17,
    "DELISTED": 214,
}

_SAMPLE_LISTINGS = (
    {
        "product_id": "1005013916936368",
        "store_name": ONLINE_LISTING_STORES[0],
        "title": "骑行面罩 防风防尘透气面部防护头套",
        "category_name": "骑行面罩(Cycling Face Mask)",
        "fulfillment_type": "国内履约",
        "status": "SELLING",
        "image_url": "https://placehold.co/72x72/eaf3ef/315f4b?text=MASK",
        "variants_json": [
            {"sku_code": "QXKZ_001_White", "supply_price": 72.0, "stock": 5},
            {"sku_code": "QXKZ_001_Black", "supply_price": 26.0, "stock": 5},
        ],
    },
    {
        "product_id": "1005013916936369",
        "store_name": ONLINE_LISTING_STORES[1],
        "title": "爆米花笔 创意可书写爆米花造型中性笔",
        "category_name": "文具用品(Stationery)",
        "fulfillment_type": "国内履约",
        "status": "SELLING",
        "image_url": "https://placehold.co/72x72/fff4df/9a6a18?text=PEN",
        "variants_json": [
            {"sku_code": "POP-PEN-YELLOW", "supply_price": 8.6, "stock": 38},
            {"sku_code": "POP-PEN-PINK", "supply_price": 8.6, "stock": 24},
        ],
    },
    {
        "product_id": "1005013916936370",
        "store_name": ONLINE_LISTING_STORES[2],
        "title": "3D打印可动龙模型 桌面摆件收藏玩具",
        "category_name": "玩具与模型(Toys & Models)",
        "fulfillment_type": "海外备货",
        "status": "SELLING",
        "image_url": "https://placehold.co/72x72/edf0fa/4b588d?text=3D",
        "variants_json": [
            {"sku_code": "DRAGON_PLA_GREEN", "supply_price": 42.5, "stock": 16},
            {"sku_code": "DRAGON_PLA_BLACK", "supply_price": 42.5, "stock": 9},
        ],
    },
)

_DEMO_TITLES = (
    ("3D打印桌面收纳架 多格创意笔筒", "家居收纳(Home Storage)"),
    ("可动关节3D打印动物模型 儿童创意玩具", "玩具与模型(Toys & Models)"),
    ("迷你花瓶家居装饰摆件 3D打印设计", "家居装饰(Home Decor)"),
    ("3D打印耳机支架 桌面整理收纳配件", "电脑配件(Computer Accessories)"),
    ("创意钥匙扣挂件 轻巧便携礼品", "时尚配件(Fashion Accessories)"),
    ("自行车防尘面罩 轻薄透气运动护脸", "骑行面罩(Cycling Face Mask)"),
)


def ensure_online_listing_seed(db: Session) -> int:
    """Create the screenshot-sized demo board only when the table is empty."""
    if (db.scalar(select(func.count()).select_from(OnlineListing)) or 0) > 0:
        return 0

    rows: list[OnlineListing] = [OnlineListing(**sample) for sample in _SAMPLE_LISTINGS]
    existing_by_status = {"SELLING": 3, "PENDING": 0, "AUDITING": 0, "REJECTED": 0, "DELISTED": 0}
    now = utcnow()
    serial = 0
    for status, target_count in ONLINE_LISTING_STATUS_COUNTS.items():
        while existing_by_status[status] < target_count:
            store_index = (serial + existing_by_status[status]) % len(ONLINE_LISTING_STORES)
            title, category = _DEMO_TITLES[serial % len(_DEMO_TITLES)]
            suffix = f"{serial + 1:04d}"
            fulfillment = "海外备货" if serial % 4 == 0 else "国内履约"
            rows.append(
                OnlineListing(
                    product_id=str(1005013916937000 + serial),
                    store_name=ONLINE_LISTING_STORES[store_index],
                    title=f"{title} #{suffix}",
                    category_name=category,
                    fulfillment_type=fulfillment,
                    status=status,
                    image_url=(
                        "https://placehold.co/72x72/f1f4f2/587267?text=ITEM"
                    ),
                    variants_json=[
                        {
                            "sku_code": f"DEMO-{suffix}-A",
                            "supply_price": round(6.8 + (serial % 37) * 1.15, 2),
                            "stock": 5 + (serial % 43),
                        },
                        {
                            "sku_code": f"DEMO-{suffix}-B",
                            "supply_price": round(8.2 + (serial % 31) * 0.9, 2),
                            "stock": 2 + (serial % 29),
                        },
                    ],
                    notes="初始化展示数据",
                    created_at=now,
                    updated_at=now,
                )
            )
            existing_by_status[status] += 1
            serial += 1

    db.add_all(rows)
    db.commit()
    return len(rows)
