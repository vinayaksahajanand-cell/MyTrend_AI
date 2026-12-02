-- Mytrend_AI two-person templates: migration 006 (PostgreSQL 16 / Supabase). Run AFTER 001_jobs.sql (and 003). IDEMPOTENT. Contains NO password and NO outside call.
-- A duo job has TWO source photos; the second one's storage key is kept here. Both are deleted together after the job (input_deleted covers both). One-person jobs leave it NULL.
-- The worker's PostgresJobStore selects this column, so apply this migration BEFORE running a worker that has two-person support.

ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS input_key_2 text;
INSERT INTO public.mytrend_schema_version (version) VALUES (4) ON CONFLICT DO NOTHING;
