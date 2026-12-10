"""Event dispatcher, always-on tests: the sender against a LOCAL stand-in server, the sweep logic against fake stores/transports, the run loop, the CLI and its network
interlock. No database, no psycopg, no network beyond 127.0.0.1, no RunPod."""
import io
import json
import logging
import os
import socket
import sys
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from worker.dispatch import DispatchLimits, Dispatcher, RunPodTransport, SendResult, SweepReport, Transport
from worker.errors import Code, user_message, category, is_retryable
from worker.store_api import JobStoreError
from worker.tests.fake_runpod_http import FakeRunPodHttp
from worker.tests.pg_common import jid

KEY = "rpa_SECRET_KEY_0123456789abcdef"
ENDPOINT = "abcd1234efgh"
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def load_cli():
    import importlib.util
    spec = importlib.util.spec_from_file_location("dispatcher_cli", os.path.join(REPO, "scripts", "dispatcher.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestLimits(unittest.TestCase):
    def test_defaults_and_validation(self):
        d = DispatchLimits()
        self.assertEqual((d.base_delay_s, d.max_dispatches, d.per_sweep, d.max_attempts, d.max_job_age_s, d.breaker_failures), (120.0, 4, 20, 2, 86400.0, 3))
        for bad in ({"base_delay_s": 0.5}, {"max_dispatches": 0}, {"per_sweep": 0}, {"max_attempts": 0}, {"max_job_age_s": 0}, {"breaker_failures": 0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                DispatchLimits(**bad)

    def test_the_limits_match_the_worker_defaults(self):
        from worker.config import Limits
        self.assertEqual((DispatchLimits().max_attempts, DispatchLimits().max_job_age_s), (Limits().max_attempts, float(Limits().max_job_age_s)))

    def test_the_new_error_code_is_generic_and_service_side(self):
        self.assertEqual((category(Code.DISPATCH_FAILED), is_retryable(Code.DISPATCH_FAILED)), ("service", False))
        for leak in ("dispatch", "worker", "queue", "database", "endpoint"):
            self.assertNotIn(leak, user_message(Code.DISPATCH_FAILED).lower())


class TestRunPodTransport(unittest.TestCase):
    def setUp(self):
        self.srv = FakeRunPodHttp()
        self.addCleanup(self.srv.stop)

    def tp(self, **kw):
        return RunPodTransport(ENDPOINT, KEY, base_url=self.srv.base_url, timeout_s=kw.pop("timeout_s", 5), **kw)

    def test_the_request_has_exactly_the_documented_shape_and_only_the_job_id(self):
        r = self.tp().send(jid(1))
        self.assertEqual((r.outcome, r.request_id, r.reason), ("ok", "req-0001", ""))
        method, path, headers, body = self.srv.requests[0]
        self.assertEqual((method, path), ("POST", "/v2/%s/run" % ENDPOINT))
        self.assertEqual(headers["authorization"], "Bearer " + KEY)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(json.loads(body), {"input": {"job_id": jid(1)}})                                  # nothing else travels: no photo, no user data

    def test_status_mapping(self):
        for status, outcome, reason in ((401, "fatal", "unauthorized"), (403, "fatal", "unauthorized"), (404, "fatal", "endpoint_not_found"), (400, "fatal", "bad_request"), (409, "fatal", "endpoint_paused"),
                                         (422, "fatal", "bad_request"), (429, "retry", "http_429"), (500, "retry", "http_500"), (502, "retry", "http_502"),
                                         (503, "retry", "http_503"), (408, "retry", "http_408"), (302, "fatal", "unexpected_status"), (418, "fatal", "unexpected_status")):
            with self.subTest(status=status):
                self.srv.status = status
                r = self.tp().send(jid(1))
                self.assertEqual((r.outcome, r.reason, r.request_id), (outcome, reason, None))

    def test_a_redirect_is_not_followed(self):
        self.srv.status = 302
        self.srv.extra_headers = {"Location": "http://127.0.0.1:1/elsewhere"}
        self.assertEqual(self.tp().send(jid(1)).outcome, "fatal")
        self.assertEqual(len(self.srv.requests), 1)

    def test_bad_answers_are_retried_not_trusted(self):
        for body in (b"not json", b"[]", b"{}", b'{"id": 5}', b'{"id": "has spaces!"}', b'{"id": "' + b"x" * 200 + b'"}', b"x" * (70 * 1024)):
            with self.subTest(body=body[:12]):
                self.srv.status, self.srv.body = 200, body
                r = self.tp().send(jid(1))
                self.assertEqual((r.outcome, r.reason), ("retry", "bad_response"))

    def test_timeouts_and_refused_connections_are_retried(self):
        self.srv.delay_s = 1.5
        self.assertEqual(self.tp(timeout_s=0.3).send(jid(1)), SendResult("retry", None, "network"))
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        r = RunPodTransport(ENDPOINT, KEY, base_url="http://127.0.0.1:%d/v2" % port, timeout_s=2).send(jid(1))
        self.assertEqual((r.outcome, r.reason), ("retry", "network"))

    def test_a_bad_job_id_is_never_sent(self):
        for bad in ("short", "G" * 24, "../x", None, 5, jid(1) + "\n"):
            with self.subTest(bad=bad):
                self.assertEqual(self.tp().send(bad).reason, "bad_job_id")
        self.assertEqual(self.srv.requests, [])

    def test_the_api_key_never_appears_in_results_reprs_or_error_messages(self):
        t = self.tp()
        self.assertNotIn(KEY, repr(t))
        self.assertNotIn(ENDPOINT, repr(t))
        for status in (200, 401, 500):
            self.srv.status = status
            self.assertNotIn(KEY, repr(t.send(jid(1))))
        for args in (("bad id!", KEY), (ENDPOINT, ""), (ENDPOINT, "key\nwith newline")):
            with self.assertRaises(ValueError) as cm:
                RunPodTransport(*args, base_url=self.srv.base_url)
            self.assertNotIn(KEY, str(cm.exception))
            self.assertNotIn("newline", str(cm.exception))
        with self.assertRaises(ValueError):
            RunPodTransport(ENDPOINT, KEY, base_url="ftp://example.invalid/v2")

    def test_the_default_base_url_points_at_runpod_but_is_never_used_here(self):
        t = RunPodTransport(ENDPOINT, KEY)
        self.assertEqual(t.host, "api.runpod.ai")                                                          # constructing it contacts nothing


class FakeStore:
    def __init__(self, picked=(), maint=None):
        self.picked, self.calls = list(picked), []
        self.maint = maint or {"requeued": 0, "failed": 0, "expired": 0, "exhausted": 0}
        self.fail_release = self.fail_record = self.fail_maint = False

    def maintenance(self, lim):
        self.calls.append("maintenance")
        if self.fail_maint:
            raise JobStoreError("the job database is unavailable")
        return self.maint

    def sweep(self, lim):
        self.calls.append("sweep")
        return list(self.picked)

    def record(self, job_id, request_id):
        self.calls.append(("record", job_id, request_id))
        if self.fail_record:
            raise JobStoreError("x")
        return True

    def release(self, job_id):
        self.calls.append(("release", job_id))
        if self.fail_release:
            raise JobStoreError("x")
        return True


class ScriptedTransport(Transport):
    def __init__(self, script):
        self.script, self.sent = list(script), []

    def send(self, job_id):
        self.sent.append(job_id)
        r = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(r, Exception):
            raise r
        return r


OK = lambda n=1: SendResult("ok", request_id="req-%d" % n)  # noqa: E731
RETRY = SendResult("retry", reason="http_503")
FATAL = SendResult("fatal", reason="unauthorized")


class TestSweep(unittest.TestCase):
    def picked(self, n):
        return [(jid(i), 1) for i in range(1, n + 1)]

    def test_maintenance_first_then_one_event_per_picked_job_and_the_request_id_is_recorded(self):
        st = FakeStore(self.picked(3), {"requeued": 2, "failed": 1, "expired": 0, "exhausted": 0})
        tr = ScriptedTransport([OK(1), OK(2), OK(3)])
        rep = Dispatcher(st, tr).sweep()
        self.assertEqual(st.calls[:2], ["maintenance", "sweep"])
        self.assertEqual((tr.sent, rep.sent, rep.released, rep.breaker_tripped, rep.fatal), ([jid(1), jid(2), jid(3)], [jid(1), jid(2), jid(3)], [], False, None))
        self.assertEqual([c for c in st.calls if isinstance(c, tuple)], [("record", jid(1), "req-1"), ("record", jid(2), "req-2"), ("record", jid(3), "req-3")])
        self.assertEqual(rep.maintenance["requeued"], 2)

    def test_a_failed_send_gives_the_dispatch_back_and_a_success_resets_the_breaker_count(self):
        st = FakeStore(self.picked(4))
        tr = ScriptedTransport([RETRY, RETRY, OK(), RETRY])
        rep = Dispatcher(st, tr, DispatchLimits(breaker_failures=3)).sweep()
        self.assertEqual((rep.sent, rep.released, rep.breaker_tripped), ([jid(3)], [jid(1), jid(2), jid(4)], False))
        self.assertEqual([c for c in st.calls if isinstance(c, tuple) and c[0] == "release"], [("release", jid(1)), ("release", jid(2)), ("release", jid(4))])

    def test_the_breaker_ends_the_sweep_and_gives_back_everything_not_sent(self):
        st = FakeStore(self.picked(6))
        tr = ScriptedTransport([RETRY])
        rep = Dispatcher(st, tr, DispatchLimits(breaker_failures=3)).sweep()
        self.assertEqual((len(tr.sent), rep.breaker_tripped, rep.sent), (3, True, []))                      # only three attempts were made
        self.assertEqual(sorted(rep.released), sorted(jid(i) for i in range(1, 7)))                          # all six dispatches given back
        self.assertEqual(sum(1 for c in st.calls if isinstance(c, tuple) and c[0] == "release"), 6)

    def test_a_fatal_answer_stops_the_dispatcher_for_good_and_gives_everything_back(self):
        st = FakeStore(self.picked(4))
        tr = ScriptedTransport([OK(), FATAL])
        d = Dispatcher(st, tr)
        rep = d.sweep()
        self.assertEqual((rep.sent, sorted(rep.released), rep.fatal, d.fatal), ([jid(1)], [jid(2), jid(3), jid(4)], "unauthorized", "unauthorized"))
        self.assertEqual(len(tr.sent), 2)                                                                   # nothing was sent after the fatal answer
        calls = len(st.calls)
        with self.assertRaises(RuntimeError):
            d.sweep()                                                                                       # refuses to continue
        self.assertEqual(len(st.calls), calls)

    def test_a_transport_exception_counts_as_a_retryable_failure(self):
        st = FakeStore(self.picked(2))
        rep = Dispatcher(st, ScriptedTransport([RuntimeError("boom with secret " + KEY)])).sweep()
        self.assertEqual((rep.sent, len(rep.released)), ([], 2))

    def test_store_errors_while_giving_back_or_recording_do_not_crash_the_sweep(self):
        st = FakeStore(self.picked(2))
        st.fail_release = st.fail_record = True
        rep = Dispatcher(st, ScriptedTransport([OK(), RETRY])).sweep()
        self.assertEqual((rep.sent, rep.released), ([jid(1)], [jid(2)]))
        st2 = FakeStore(self.picked(1))
        st2.fail_maint = True
        with self.assertRaises(JobStoreError):
            Dispatcher(st2, ScriptedTransport([OK()])).sweep()

    def test_nothing_due_means_nothing_sent(self):
        st = FakeStore([])
        tr = ScriptedTransport([OK()])
        rep = Dispatcher(st, tr).sweep()
        self.assertEqual((tr.sent, rep.sent, rep.released), ([], [], []))

    def test_logs_never_contain_the_api_key_even_when_the_transport_blows_up(self):
        st = FakeStore(self.picked(3))
        with self.assertLogs("worker.dispatch", level="INFO") as cm:
            Dispatcher(st, ScriptedTransport([RuntimeError(KEY), FATAL])).sweep()
        text = "\n".join("%s %s" % (r.getMessage(), sorted(r.__dict__.items(), key=str)) for r in cm.records)
        self.assertNotIn(KEY, text)

    def test_summary_has_counts_only(self):
        rep = SweepReport(maintenance={"requeued": 1}, sent=[jid(1), jid(2)], released=[jid(3)])
        self.assertEqual(rep.summary(), {"maintenance": {"requeued": 1}, "sent": 2, "released": 1, "breaker_tripped": False, "fatal": None})


class TestRunLoop(unittest.TestCase):
    def loop(self, store, transport, sweeps, interval=30.0):
        stop = threading.Event()
        delays = []
        count = [0]

        def sleep(d):
            delays.append(d)
            count[0] += 1
            if count[0] >= sweeps:
                stop.set()
        d = Dispatcher(store, transport, DispatchLimits(breaker_failures=1))
        return d.run_forever(interval, stop, sleep), delays

    def test_normal_sweeps_wait_the_interval(self):
        res, delays = self.loop(FakeStore([]), ScriptedTransport([OK()]), 3, interval=12.0)
        self.assertEqual((res, delays), ("stopped", [12.0, 12.0, 12.0]))

    def test_a_tripped_breaker_backs_off_60_120_240_and_a_clean_sweep_resets_it(self):
        st = FakeStore([(jid(1), 1)])
        res, delays = self.loop(st, ScriptedTransport([RETRY]), 4)
        self.assertEqual(delays, [60.0, 120.0, 240.0, 300.0])                                               # capped at 300
        st2 = FakeStore([(jid(1), 1)])
        tr = ScriptedTransport([RETRY, OK()])
        _res, delays2 = self.loop(st2, tr, 3)
        self.assertEqual(delays2, [60.0, 30.0, 30.0])

    def test_a_database_outage_backs_off_and_recovers(self):
        st = FakeStore([])
        st.fail_maint = True
        _res, delays = self.loop(st, ScriptedTransport([OK()]), 3)
        self.assertEqual(delays, [60.0, 120.0, 240.0])

    def test_a_fatal_answer_ends_the_loop_with_fatal(self):
        res, delays = self.loop(FakeStore([(jid(1), 1)]), ScriptedTransport([FATAL]), 5)
        self.assertEqual((res, delays), ("fatal", []))

    def test_the_stop_event_ends_the_loop_without_sweeping(self):
        stop = threading.Event()
        stop.set()
        st = FakeStore([(jid(1), 1)])
        self.assertEqual(Dispatcher(st, ScriptedTransport([OK()])).run_forever(1, stop), "stopped")
        self.assertEqual(st.calls, [])


class TestCli(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()
        self.lines = []
        self.env = {"DISPATCH_DATABASE_URL": "postgresql://mytrend_dispatcher:db-secret-pw-77@127.0.0.1:5432/x", "RUNPOD_API_KEY": KEY, "RUNPOD_ENDPOINT_ID": ENDPOINT}

    def run_cli(self, argv, env=None, store=None, transport=None):
        st = store or FakeStore([(jid(1), 1)])
        tr = transport or ScriptedTransport([OK()])
        code = self.cli.main(argv, dict(self.env, **(env or {})), self.lines.append, transport_factory=lambda e, k, base_url: tr, store_factory=lambda dsn: _Closable(st))
        return code, st, tr

    def text(self):
        return "\n".join(self.lines)

    def test_the_interlock_refuses_any_non_local_host_without_the_flag(self):
        for url in ("https://api.runpod.ai/v2", "http://example.invalid/v2", "http://192.168.1.5:8000/v2"):
            with self.subTest(url=url):
                self.lines.clear()
                code, st, tr = self.run_cli(["--once", "--base-url", url])
                self.assertEqual((code, tr.sent, st.calls), (2, [], []))                                    # refused before anything was built or sent
                self.assertIn("--allow-network", self.text())
        self.lines.clear()
        self.assertEqual(self.run_cli(["--once"])[0], 2)                                                    # the DEFAULT target is RunPod: also refused

    def test_the_flag_allows_a_non_local_host(self):
        code, st, tr = self.run_cli(["--once", "--base-url", "https://api.runpod.ai/v2", "--allow-network"])
        self.assertEqual((code, tr.sent), (0, [jid(1)]))

    def test_local_hosts_need_no_flag_and_output_is_counts_only(self):
        code, st, tr = self.run_cli(["--once", "--base-url", "http://127.0.0.1:9/v2"])
        self.assertEqual(code, 0)
        out = json.loads(self.lines[-1])
        self.assertEqual((out["sent"], out["released"], out["fatal"]), (1, 0, None))
        for secret in (KEY, "db-secret-pw-77", jid(1), ENDPOINT):
            self.assertNotIn(secret, self.text())

    def test_missing_configuration_names_only_the_variables(self):
        for missing in ("DISPATCH_DATABASE_URL", "RUNPOD_API_KEY", "RUNPOD_ENDPOINT_ID"):
            self.lines.clear()
            env = dict(self.env)
            env.pop(missing)
            code = self.cli.main(["--once", "--base-url", "http://127.0.0.1:9/v2"], env, self.lines.append)
            self.assertEqual(code, 2)
            self.assertIn(missing, self.text())
            for secret in (KEY, "db-secret-pw-77"):
                self.assertNotIn(secret, self.text())

    def test_bad_numbers_and_bad_arguments(self):
        self.assertEqual(self.run_cli(["--once", "--base-url", "http://127.0.0.1:9/v2"], env={"DISPATCH_MAX_DISPATCHES": "many"})[0], 2)
        self.assertNotIn("many", self.text())
        self.assertEqual(self.run_cli(["--once", "--base-url", "http://127.0.0.1:9/v2"], env={"DISPATCH_BASE_DELAY_S": "0.1"})[0], 2)
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.cli.main(["--bogus"], dict(self.env), self.lines.append), 2)

    def test_exit_codes_for_fatal_and_database_trouble(self):
        code, _s, _t = self.run_cli(["--once", "--base-url", "http://127.0.0.1:9/v2"], transport=ScriptedTransport([FATAL]))
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(self.lines[-1])["fatal"], "unauthorized")
        st = FakeStore()
        st.fail_maint = True
        self.lines.clear()
        code, _s, _t = self.run_cli(["--once", "--base-url", "http://127.0.0.1:9/v2"], store=st)
        self.assertEqual((code, json.loads(self.lines[-1])), (3, {"error": "database_unavailable"}))

    def test_the_cli_really_sends_to_a_local_server_and_the_server_sees_the_key_only_in_the_header(self):
        srv = FakeRunPodHttp()
        self.addCleanup(srv.stop)
        cli = load_cli()
        lines = []
        code = cli.main(["--once", "--base-url", srv.base_url], dict(self.env), lines.append, store_factory=lambda dsn: _Closable(FakeStore([(jid(1), 1), (jid(2), 1)])))
        self.assertEqual(code, 0)
        self.assertEqual(len(srv.requests), 2)
        self.assertEqual({json.loads(r[3])["input"]["job_id"] for r in srv.requests}, {jid(1), jid(2)})
        self.assertTrue(all(r[2]["authorization"] == "Bearer " + KEY for r in srv.requests))
        self.assertNotIn(KEY, "\n".join(lines))


class _Closable:
    def __init__(self, inner):
        self._i = inner

    def __getattr__(self, name):
        return getattr(self._i, name)

    def close(self):
        pass


if __name__ == "__main__":
    unittest.main()
