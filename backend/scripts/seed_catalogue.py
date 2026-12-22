import argparse
import json
import sys
from itertools import batched
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert

from app.core.database import get_engine
from app.models import Dish, DishAllergen, Restaurant
from app.schemas.catalogue import DATASET_DIR, Catalogue, load_catalogue
from scripts.catalogue_report import summarize


def seed(engine, catalogue: Catalogue) -> None:
    restaurants, dishes, allergens = catalogue.rows()
    with engine.begin() as connection:
        for model, rows in ((Restaurant, restaurants), (Dish, dishes)):
            table = model.__table__
            statement = insert(table)
            upsert = statement.on_conflict_do_update(
                index_elements=[table.c.id],
                set_={c.name: statement.excluded[c.name] for c in table.c if not c.primary_key},
            )
            for batch in batched(rows, 500):
                connection.execute(upsert, list(batch))
        for batch in batched((d["id"] for d in dishes), 500):
            connection.execute(delete(DishAllergen).where(DishAllergen.dish_id.in_(batch)))
        for batch in batched(allergens, 500):
            connection.execute(DishAllergen.__table__.insert(), list(batch))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Validate and seed the catalogue")
    parser.add_argument("--dataset-dir", type=Path, default=DATASET_DIR)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        catalogue = load_catalogue(args.dataset_dir)
    except (ValueError, OSError) as exc:
        print(f"Dataset validation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summarize(*catalogue.rows()), sort_keys=True))
    if not args.dry_run:
        try:
            seed(get_engine(), catalogue)
        except Exception as exc:
            print(
                f"Seed failed ({type(exc).__name__}); transaction not confirmed.", file=sys.stderr
            )
            return 1
        print("Catalogue committed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
