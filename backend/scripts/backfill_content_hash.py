"""One-off: fill contracts.content_hash for rows created before duplicate detection existed.

Run from backend/ after applying supabase/migrations/2026-12-01_contract_content_hash.sql:

    .venv\\Scripts\\python -m scripts.backfill_content_hash          # dry run: counts + duplicate groups
    .venv\\Scripts\\python -m scripts.backfill_content_hash --apply  # write the hashes

Uses SUPABASE_URL / SUPABASE_SERVICE_KEY from the environment or backend/.env. It only sets content_hash
where it is null (computed from raw_text, the extracted text the upload path stores); no other column is
touched and nothing is deleted. Duplicate groups are reported, never removed.
"""
from __future__ import annotations

import sys
from collections import defaultdict

from app.config import Settings
from app.services.fingerprint import content_hash


def main(apply: bool) -> int:
    settings = Settings()
    if not settings.supabase_enabled:
        print("SUPABASE_URL / SUPABASE_SERVICE_KEY are not set.")
        return 1
    from supabase import create_client

    db = create_client(settings.supabase_url, settings.supabase_service_key)
    rows = db.table("contracts").select("id,title,created_at,raw_text,content_hash").order("created_at").execute().data
    missing = [r for r in rows if not r.get("content_hash")]
    print(f"{len(rows)} contracts, {len(missing)} without content_hash.")
    if apply:
        for r in missing:
            r["content_hash"] = content_hash(r.get("raw_text") or "")
            db.table("contracts").update({"content_hash": r["content_hash"]}).eq("id", r["id"]).is_(
                "content_hash", "null").execute()
        print(f"Backfilled {len(missing)} rows.")
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        h = r.get("content_hash") or content_hash(r.get("raw_text") or "")
        groups[h].append(r)
    dups = [g for g in groups.values() if len(g) > 1]
    print(f"{len(dups)} duplicate group(s).")
    for i, g in enumerate(dups, 1):
        print(f"  Group {i}:")
        for r in g:
            print(f"    {r['id']}  {r['created_at']}  {r['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv[1:]))
