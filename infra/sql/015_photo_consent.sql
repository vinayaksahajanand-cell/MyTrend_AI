-- Mytrend_AI production photo consent (MVP user declaration): migration 015 (PostgreSQL 16 / Supabase). Run AFTER 001 and 007. IDEMPOTENT. Contains NO password and NO outside call.
-- One row per photo of a job: the user's two declarations (18 or older; owns the face or has the permission of the person shown), the SHA-256 of the exact stored photo bytes and the version id of
-- the wording the user was shown. The API role inserts it in the SAME transaction as the job; the worker role only reads it and refuses to render without a matching row.
-- NOT a legal text: the wording itself lives in the client; only its version id is stored here. The owner/legal approves the wording before production use.
-- No foreign key to jobs on purpose (like job_reports): the record is the audit trail and outlives the pruned job row. Nobody has UPDATE or DELETE; erase/retention is an owner decision.

CREATE TABLE IF NOT EXISTS public.photo_consent (
  job_id           text NOT NULL CHECK (job_id ~ '^[0-9a-f]{24}$'),
  slot             smallint NOT NULL CHECK (slot IN (1, 2)),
  user_id          text NOT NULL,
  photo_sha256     text NOT NULL CHECK (photo_sha256 ~ '^[0-9a-f]{64}$'),
  adult_confirmed  boolean NOT NULL CHECK (adult_confirmed),             -- a "no" is never stored: the API refuses the job instead
  rights_confirmed boolean NOT NULL CHECK (rights_confirmed),
  wording_version  text NOT NULL CHECK (wording_version ~ '^[A-Za-z0-9._-]{1,32}$'),
  attested_at      double precision NOT NULL,
  PRIMARY KEY (job_id, slot)
);

ALTER TABLE public.photo_consent ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.photo_consent FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN EXECUTE 'REVOKE ALL ON public.photo_consent FROM anon'; END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN EXECUTE 'REVOKE ALL ON public.photo_consent FROM authenticated'; END IF;
END $$;

REVOKE ALL ON public.photo_consent FROM mytrend_api;
GRANT INSERT (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) ON public.photo_consent TO mytrend_api;
DROP POLICY IF EXISTS mytrend_api_consent_insert ON public.photo_consent;
CREATE POLICY mytrend_api_consent_insert ON public.photo_consent FOR INSERT TO mytrend_api
  WITH CHECK (user_id = current_setting('app.user_id', true)
              AND EXISTS (SELECT 1 FROM public.jobs j WHERE j.id = photo_consent.job_id AND j.user_id = photo_consent.user_id));       -- only for a job of the SAME user, checked by the database

REVOKE ALL ON public.photo_consent FROM mytrend_worker;
GRANT SELECT ON public.photo_consent TO mytrend_worker;
DROP POLICY IF EXISTS mytrend_worker_consent_select ON public.photo_consent;
CREATE POLICY mytrend_worker_consent_select ON public.photo_consent FOR SELECT TO mytrend_worker USING (true);

INSERT INTO public.mytrend_schema_version (version) VALUES (13) ON CONFLICT DO NOTHING;
