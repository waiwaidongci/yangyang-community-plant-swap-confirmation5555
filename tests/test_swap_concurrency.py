import statistics
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from json import dumps, loads
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from service.application import Application
from service.domain import workflow
from service.http_api import ApiServer


def eight_household_event(event_id):
    return dumps({'event': f'ev{event_id:03d}', 'at': 100,
                  'households': [{'household': f'h{i}', 'offers': [f'k{i}'],
                                  'wanted': [f'k{(i + 1) % 8}']} for i in range(8)]})


class ConcurrentArrangementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        app = Application(Path(directory.name) / 'swap.db', workflow.configure,
                          workflow.ACTIONS, workflow.REPLAY_ACTIONS)
        cls.server = ApiServer(('127.0.0.1', 0), app)
        cls.addClassCleanup(cls.server.server_close)
        worker = Thread(target=cls.server.serve_forever,
                        kwargs={'poll_interval': 0.02}, daemon=True)
        worker.start()
        cls.addClassCleanup(worker.join, 2)
        cls.addClassCleanup(cls.server.shutdown)

    def post(self, event_id, operator):
        conn = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            headers = {'Content-Type': 'application/json',
                       'Idempotency-Key': f'op{operator}-ev{event_id:03d}'}
            started = time.perf_counter()
            conn.request('POST', '/v1/actions/arrange-swap-tables',
                         eight_household_event(event_id), headers)
            response = conn.getresponse()
            elapsed = (time.perf_counter() - started) * 1000
            body = loads(response.read())
            return response.status, elapsed, body
        finally:
            conn.close()

    def test_two_operators_arrange_eight_households_within_latency_budget(self):
        jobs = [(event_id, event_id % 2) for event_id in range(40)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda job: self.post(*job), jobs))
        self.assertTrue(all(status == 200 for status, _, _ in outcomes))
        self.assertTrue(all(body['result']['seated'] == 8 for _, _, body in outcomes))
        latencies = sorted(elapsed for _, elapsed, _ in outcomes)
        p95 = latencies[int(0.95 * len(latencies)) - 1]
        self.assertLess(p95, 90)

    def test_retry_of_same_event_returns_the_same_seating(self):
        status, _, first = self.post(70, 1)
        self.assertEqual(status, 200)
        status, _, replay = self.post(70, 1)
        self.assertEqual(status, 200)
        self.assertTrue(replay['replayed'])
        self.assertEqual(first['result']['tables'], replay['result']['tables'])

    def test_table_lookup_and_checkin_flow_over_http(self):
        def call(action, payload, key=None):
            conn = HTTPConnection(*self.server.server_address, timeout=5)
            headers = {'Content-Type': 'application/json'}
            if key:
                headers['Idempotency-Key'] = key
            conn.request('POST', f'/v1/actions/{action}', dumps(payload), headers)
            response = conn.getresponse()
            body = loads(response.read())
            conn.close()
            return response.status, body

        event = {'event': 'http-fair', 'at': 1, 'households': [
            {'household': 'a', 'offers': ['mint'], 'wanted': ['sage']},
            {'household': 'b', 'offers': ['sage'], 'wanted': ['mint']}]}
        status, body = call('arrange-swap-tables', event, 'http-arrange')
        self.assertEqual(status, 200)
        status, checkin = call('checkin-swap-table',
                               {'event': 'http-fair', 'household': 'a', 'at': 50},
                               'http-checkin')
        self.assertEqual(status, 200)
        table = checkin['result']['table']
        status, view = call('read-swap-table', {'event': 'http-fair', 'table': table})
        self.assertEqual(status, 200)
        self.assertEqual(view['result']['arrived'], {'a': 50})


if __name__ == '__main__':
    unittest.main()
