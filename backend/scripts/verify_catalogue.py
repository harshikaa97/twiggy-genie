import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from app.core.database import get_engine
from app.models import Dish, DishAllergen, Restaurant
from app.schemas.catalogue import DATASET_DIR, load_catalogue
from scripts.catalogue_report import summarize


def compare(source, actual):
    differences = {}
    for name, keys, expected_rows, rows in zip(
        ("restaurants", "dishes", "dish_allergens"),
        (("id",), ("id",), ("dish_id", "allergen")),
        source,
        actual,
        strict=True,
    ):

        def key(row):
            return tuple(row[k] for k in keys)

        expected = {key(r): r for r in expected_rows}
        observed = {key(r): r for r in rows}
        duplicates = Counter(key(r) for r in rows)
        changed = [
            {"key": k, "fields": sorted(f for f in expected[k] if expected[k][f] != observed[k][f])}
            for k in sorted(expected.keys() & observed.keys())
            if expected[k] != observed[k]
        ]
        differences[name] = {
            "duplicates": [k for k, n in duplicates.items() if n > 1],
            "missing_records": sorted(expected.keys() - observed.keys()),
            "extra_records": sorted(observed.keys() - expected.keys()),
            "changed_records": changed,
            "missing_fields": [
                {"key": key(r), "field": f}
                for r in rows
                for f, v in r.items()
                if v is None or v == ""
            ],
        }
    restaurant_ids = {r["id"] for r in actual[0]}
    dish_ids = {d["id"] for d in actual[1]}
    differences["dishes"]["orphans"] = [
        d["id"] for d in actual[1] if d["restaurant_id"] not in restaurant_ids
    ]
    differences["dish_allergens"]["orphans"] = [
        dict(a) for a in actual[2] if a["dish_id"] not in dish_ids
    ]
    return differences


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare PostgreSQL catalogue with canonical JSON")
    parser.add_argument("--dataset-dir", type=Path, default=DATASET_DIR)
    args = parser.parse_args(argv)
    try:
        source = load_catalogue(args.dataset_dir).rows()
        engine = get_engine().execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True
        )
        with engine.connect() as connection:
            actual = [
                connection.execute(select(model.__table__)).mappings().all()
                for model in (Restaurant, Dish, DishAllergen)
            ]
        differences = compare(source, actual)
        print(
            json.dumps(
                {
                    "source": summarize(*source),
                    "database": summarize(*actual),
                    "differences": differences,
                },
                indent=2,
            )
        )
        return int(any(any(group.values()) for group in differences.values()))
    except Exception as exc:
        print(f"Catalogue verification failed ({type(exc).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
