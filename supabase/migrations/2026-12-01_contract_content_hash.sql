-- 2026-12-01: duplicate-contract detection.
-- Additive only: a nullable fingerprint column plus a (non-unique) index. Intentional duplicates are allowed,
-- so this is deliberately NOT a unique index. Safe to run more than once.
-- content_hash = sha256 of the extracted contract text, normalised (NFKC, lowercase, whitespace collapsed,
-- stripped). Backfill existing rows with backend/scripts/backfill_content_hash.py.

alter table contracts add column if not exists content_hash text;  -- internal; never returned by the API
create index if not exists idx_contracts_content_hash on contracts (content_hash);
