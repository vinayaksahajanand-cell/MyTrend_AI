-- Mytrend_AI scheduled recovery with pg_cron (Supabase). OPTIONAL, SEPARATE from 001, and **NOT applied or tested anywhere yet**:
-- the local test Postgres container has no pg_cron, and no Supabase project exists. Do not assume this is running.
--
-- What it does: every minute, jobs whose worker died (expired lease) are put back to 'queued' (or failed with WORKER_LOST when attempts are used up); every 10 minutes,
-- jobs older than the maximum age are failed (EXPIRED). It ONLY changes rows. It does NOT re-send the Serverless event: something else (the backend, not built)
-- must notice 'queued' jobs and dispatch them again. Without that, a requeued job waits until some other event reaches a worker.
--
-- The numbers MUST equal the worker's Limits: 2 = max_attempts, 86400 = max_job_age_s (24 h, the project's selfie-retention backstop).
-- Requires: Supabase dashboard > Database > Extensions > enable "pg_cron" (the extension is created below if your role may). Run as the project owner (postgres).

CREATE EXTENSION IF NOT EXISTS pg_cron;

SELECT cron.schedule('mytrend-recover-stale', '* * * * *', $$SELECT public.mytrend_recover_stale(2)$$);
SELECT cron.schedule('mytrend-expire-old', '*/10 * * * *', $$SELECT public.mytrend_expire_old(86400)$$);

-- Check:    SELECT jobid, jobname, schedule, active FROM cron.job WHERE jobname LIKE 'mytrend-%';
--           SELECT status, return_message, start_time FROM cron.job_run_details ORDER BY start_time DESC LIMIT 5;
-- Roll back: SELECT cron.unschedule('mytrend-recover-stale'); SELECT cron.unschedule('mytrend-expire-old');
