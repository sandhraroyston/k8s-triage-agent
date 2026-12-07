"""Load runbooks/*.md into Postgres for full-text search.

Run from the repo root:  uv run python scripts/load_runbooks.py
Safe to run again after editing a runbook: rows are replaced by file name.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from agent.config import DATABASE_URL  # noqa: E402

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS runbooks (
    name text PRIMARY KEY,
    body text NOT NULL,
    tsv  tsvector GENERATED ALWAYS AS (to_tsvector('english', name || ' ' || body)) STORED
)
"""
CREATE_INDEX = "CREATE INDEX IF NOT EXISTS runbooks_tsv ON runbooks USING gin (tsv)"
UPSERT = """
INSERT INTO runbooks (name, body) VALUES (%s, %s)
ON CONFLICT (name) DO UPDATE SET body = EXCLUDED.body
"""


def main() -> None:
    files = sorted((ROOT / "runbooks").glob("*.md"))
    if not files:
        sys.exit("no runbooks found in runbooks/")
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute(CREATE_TABLE)
        conn.execute(CREATE_INDEX)
        for f in files:
            conn.execute(UPSERT, (f.stem, f.read_text()))
            print(f"loaded {f.stem}")
    print(f"done: {len(files)} runbooks")


if __name__ == "__main__":
    main()