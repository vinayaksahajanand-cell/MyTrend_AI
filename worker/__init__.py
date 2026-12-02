"""Mytrend_AI production worker: LOCAL job core (milestone W0). Standard library only; no GPU, no network, no cloud. See notes/production_worker_job_core_report_2026-11-30.md."""

import logging as _logging

_logging.getLogger("worker").addHandler(_logging.NullHandler())   # the application decides where logs go
