-- Mytrend_AI production event sender: migration 005 = TURN IT ON the schedule and the insert trigger. NOT applied or tested anywhere. Apply ONLY after the real-project checks
-- in docs/DISPATCH_DESIGN.md section 10 have passed and the owner has decided to contact the platform. Requires 001, 003, 004 and the pg_cron extension.
-- Even after this file runs, nothing is sent until the control row is enabled (004 starts it disabled): UPDATE public.mytrend_dispatch_control SET enabled = true, paused_reason = NULL WHERE id = 1;
--
-- Every minute the sweep runs (maintenance + due jobs). The statement-level trigger runs the same sweep right after jobs are inserted, so a new job does not wait up to a minute;
-- the trigger function swallows its own errors, so a dispatch problem can never make a job INSERT fail.
-- pg_cron sub-minute schedules ('10 seconds') depend on the pg_cron version (UNVERIFIED); every minute is the safe default.

CREATE EXTENSION IF NOT EXISTS pg_cron;

SELECT cron.schedule('mytrend-dispatch', '* * * * *', $$SELECT public.mytrend_dispatch_via_pg_net()$$);

DROP TRIGGER IF EXISTS mytrend_dispatch_on_insert ON public.jobs;
CREATE TRIGGER mytrend_dispatch_on_insert AFTER INSERT ON public.jobs FOR EACH STATEMENT EXECUTE FUNCTION public.mytrend_dispatch_after_insert();

-- Check:     SELECT jobid, jobname, schedule, active FROM cron.job WHERE jobname = 'mytrend-dispatch';
--            SELECT status, return_message, start_time FROM cron.job_run_details ORDER BY start_time DESC LIMIT 5;
-- Stop now:  SELECT public.mytrend_dispatch_pause('stopped by the owner');                       (the schedule keeps running but sends nothing)
-- Roll back: SELECT cron.unschedule('mytrend-dispatch'); DROP TRIGGER mytrend_dispatch_on_insert ON public.jobs;
