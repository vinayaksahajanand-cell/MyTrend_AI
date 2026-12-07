-- Owner-run rollback of migration 015. DESTRUCTIVE: it erases every stored consent record (the audit trail). Export first:  \copy public.photo_consent TO 'photo_consent_backup.csv' CSV HEADER
-- Without this table a production worker that requires consent (CONSENT_REQUIRED / MYTREND_ENV=production) refuses every job: roll the workers back first.
DROP TABLE IF EXISTS public.photo_consent;
DELETE FROM public.mytrend_schema_version WHERE version = 13;
