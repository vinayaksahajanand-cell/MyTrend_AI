-- ROLLBACK of infra/sql/012_gpu_claim_gate.sql. Run by the OWNER with an admin connection ONLY.
-- FIRST set GPU_CLAIM_GATE_ENABLED off (or unset it) on every worker: a worker that still asks gpu_claims_blocked() would fail every claim once the function is gone.
-- No job data is touched; only the gate row, the functions and version 10 are removed.
DROP FUNCTION IF EXISTS public.gpu_stop_if_idle(text, bigint, bigint, text);
DROP FUNCTION IF EXISTS public.gpu_hold_gate(text, bigint, double precision);
DROP FUNCTION IF EXISTS public.gpu_begin_drain(text, bigint, bigint, double precision);
DROP FUNCTION IF EXISTS public.gpu_claims_blocked();
DROP TABLE IF EXISTS public.gpu_claim_gate;
DELETE FROM public.mytrend_schema_version WHERE version = 10;
