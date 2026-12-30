"""Reconcile warehouse stock with active AliExpress listing variant SKUs.

The command is a read-only dry run unless ``--commit`` is passed. The commit
path checks the expected core SKU and quantity totals before changing records;
all stock rows outside the SELLING/positive-stock intersection are removed,
while inventory transaction history remains intact.

Production example:
    docker exec aliexpress-monitor-backend-1 \
      python scripts/reconcile_active_stock.py --commit
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select

from app.db.models import Warehouse
from app.db.session import get_session_factory
from app.services.inventory import (
    apply_active_inventory_reconciliation,
    plan_active_inventory_reconciliation,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--warehouse-code",
        default="WH_TX",
        help="warehouse code to reconcile (default: WH_TX); use --all-warehouses to omit",
    )
    parser.add_argument(
        "--all-warehouses",
        action="store_true",
        help="reconcile every warehouse instead of the selected warehouse code",
    )
    parser.add_argument("--commit", action="store_true", help="apply the reviewed plan")
    parser.add_argument("--expect-sku-count", type=int, default=163)
    parser.add_argument("--expect-total", type=int, default=3097)
    parser.add_argument("--expect-available", type=int, default=2905)
    parser.add_argument(
        "--allow-count-mismatch",
        action="store_true",
        help="allow commit when the planned SKU or quantity totals differ from expectations",
    )
    parser.add_argument(
        "--allow-incomplete-profiles",
        action="store_true",
        help="allow commit if a retained product still lacks name, positive cost, or image",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    factory = get_session_factory()
    with factory() as db:
        warehouse_id = None
        if not args.all_warehouses:
            warehouse = db.scalar(select(Warehouse).where(Warehouse.code == args.warehouse_code))
            if warehouse is None:
                print(
                    json.dumps(
                        {"status": "rejected", "error": f"warehouse not found: {args.warehouse_code}"},
                        ensure_ascii=False,
                    ),
                    file=sys.stderr,
                )
                return 2
            warehouse_id = warehouse.id

        plan = plan_active_inventory_reconciliation(db, warehouse_id=warehouse_id)
        summary = plan.summary()
        summary.update(
            {
                "mode": "commit_requested" if args.commit else "dry_run",
                "warehouse_id": warehouse_id,
                "warehouse_code": None if args.all_warehouses else args.warehouse_code,
                "expected": {
                    "sku_count": args.expect_sku_count,
                    "total_quantity": args.expect_total,
                    "available_quantity": args.expect_available,
                },
                "database_writes": False,
            }
        )
        mismatches = {
            key: {"expected": expected, "actual": actual}
            for key, expected, actual in (
                ("sku_count", args.expect_sku_count, len(plan.retained_skus)),
                ("total_quantity", args.expect_total, plan.total_quantity),
                ("available_quantity", args.expect_available, plan.available_quantity),
            )
            if expected != actual
        }
        if args.commit and mismatches and not args.allow_count_mismatch:
            summary["status"] = "rejected"
            summary["count_mismatches"] = mismatches
            summary["error"] = "planned totals differ from the reviewed production targets"
            print(json.dumps(summary, ensure_ascii=False, indent=2, default=str), file=sys.stderr)
            return 2
        if args.commit and plan.incomplete_profile_skus and not args.allow_incomplete_profiles:
            summary["status"] = "rejected"
            summary["error"] = "some retained SKU profiles still lack a name, positive cost, or image"
            print(json.dumps(summary, ensure_ascii=False, indent=2, default=str), file=sys.stderr)
            return 2
        if args.commit:
            try:
                apply_active_inventory_reconciliation(db, plan)
                db.commit()
            except Exception:
                db.rollback()
                raise
            summary["database_writes"] = True
            summary["status"] = "committed"
        else:
            summary["status"] = "dry_run"
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
