-- ROLLBACK of infra/sql/011_gpu_demand.sql. Run by the OWNER with an admin connection ONLY. It only removes one read-only function and version 9; no data is lost.
-- Without the function a hosted controller cannot read the queue and treats demand as unknown (= busy): it will never start a Pod or stop one for idleness.
DROP FUNCTION IF EXISTS public.gpu_demand();
DELETE FROM public.mytrend_schema_version WHERE version = 9;
