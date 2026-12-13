import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import account

PAT = 'nap_' + 'a' * 43
SECRET = 'x' * 48
KEY = dict(id=42, key=SECRET, name='ci', status=1, expired_time=-1,
           group='auto', auto_groups=['a', 'b'], cross_group_retry=True,
           remain_quota=50, used_quota=12, unlimited_quota=False, allow_ips='127.0.0.1',
           model_limits_enabled=True, model_limits='a,b', allow_user_quota_query=False)


class AccountTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.rate = 100
        self.responses = []
        env = patch.dict(os.environ, BEEBRIDGE_PAT=PAT)
        env.start()
        self.addCleanup(env.stop)
        connection = patch('http.client.HTTPSConnection')
        self.https = connection.start()
        self.addCleanup(connection.stop)
        self.https.return_value.request.side_effect = self.request

    def request(self, method, url, body=None, headers=None):
        self.assertEqual(self.https.call_args.args[0], 'api.beeaicloud.com')
        parsed = urlsplit(url)
        resp = self.https.return_value.getresponse.return_value
        if parsed.path == '/api/status':
            self.assertNotIn('Authorization', headers)
            data = {'quota_per_unit': self.rate}
        else:
            self.assertEqual(headers['Authorization'], 'Bearer ' + PAT)
            self.calls.append((method, parsed.path, parse_qs(parsed.query), json.loads(body) if body else None))
            data = self.responses.pop(0)
        if isinstance(data, Exception):
            raise data
        if isinstance(data, tuple):
            resp.status, payload = data
        else:
            resp.status, payload = 200, {'success': True, 'data': data}
        resp.read.return_value = json.dumps(payload).encode()

    def cli(self, *args, error=False):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = account.main(args)
            except SystemExit as exc:
                code = exc.code
        text = out.getvalue() + err.getvalue()
        self.assertNotIn(PAT, text)
        self.assertNotIn(SECRET, text)
        self.assertEqual(code != 0, error, text)
        self.assertEqual(self.responses, [])
        return text if error else json.loads(out.getvalue())

    def test_balance_and_profile_minimize_fields(self):
        user = dict(id=3, display_name='test', email='user@example.org', github_id='abc', quota=125,
                    used_quota=7, setting=json.dumps(dict(language='zh', webhook_secret=SECRET)), access_token=PAT)
        self.responses = [user]
        result = self.cli('balance')
        self.assertEqual(result['quota_usd'], '1.25')
        self.assertNotIn('email', result)
        self.rate = 0
        self.responses = [user]
        result = self.cli('profile')
        self.assertEqual(result['setting'], {'language': 'zh'})
        self.assertEqual(result['github_id'], 'abc')
        self.assertEqual(result['quota'], 125)
        self.assertNotIn('quota_usd', result)

    def test_usage_sums_all_consumption_pages_not_tpm(self):
        rows = [dict(type=2, request_id=str(i), prompt_tokens=2, completion_tokens=3, quota=1)
                for i in range(101)]
        self.responses = [dict(quota=101, rpm=3, tpm=21),
                          dict(page=1, page_size=100, total=101, items=rows[:100]),
                          dict(page=2, page_size=100, total=101, items=rows[100:])]
        result = self.cli('usage', '--start', '2026-12-01', '--end', '2026-12-01', '--key-name', '测试 & CI')
        self.assertEqual((result['requests'], result['total_tokens'], result['quota_usd']), (101, 505, '1.01'))
        self.assertEqual([c[1] for c in self.calls], ['/api/log/self/stat', '/api/log/self', '/api/log/self'])
        for _, _, query, _ in self.calls:
            self.assertEqual(query['token_name'], ['测试 & CI'])
            self.assertEqual(query['start_timestamp'], ['1796054400'])
            self.assertEqual(query['end_timestamp'], ['1796140799'])
        self.assertEqual(self.calls[-1][2]['p'], ['2'])
        self.assertEqual(self.calls[-1][2]['type'], ['2'])

    def test_incomplete_usage_is_not_a_total(self):
        self.responses = [dict(quota=10), dict(page=1, page_size=100, total=1, items=[])]
        self.cli('usage', error=True)

    def test_logs_show_request_without_sensitive_payload(self):
        row = dict(type=5, request_id='r1', content=SECRET, other=PAT, quota=0)
        self.responses = [dict(page=1, page_size=20, total=1, items=[row])]
        result = self.cli('logs', '--request-id', 'r1', '--type', 'error')
        self.assertEqual(result['items'][0]['request_id'], 'r1')
        self.assertEqual(self.calls[0][2]['type'], ['5'])
        self.assertEqual(self.calls[0][2]['request_id'], ['r1'])

    def test_keys_and_detail_mask_even_unexpected_plaintext(self):
        self.responses = [dict(page=2, page_size=10, total=11, items=[KEY])]
        result = self.cli('keys', '--page', '2', '--page-size', '10')
        self.assertEqual(self.calls[0][:2], ('GET', '/api/token/'))
        self.assertIn('*', result['items'][0]['key'])
        self.responses = [dict(KEY, key='abcd**********wxyz')]
        self.assertEqual(self.cli('key', '42')['key'], 'abcd**********wxyz')

    def test_reveal_only_writes_private_new_file(self):
        with tempfile.TemporaryDirectory() as folder:
            for i, prefix in enumerate(['', 'sk-']):
                path = Path(folder) / str(i)
                self.responses = [dict(key=prefix + SECRET)]
                self.cli('reveal', '42', '--out', str(path))
                self.assertEqual(self.calls[-1][:2], ('POST', '/api/token/42/key'))
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.cli('reveal', '42', '--out', str(path), error=True)
                self.assertEqual(path.read_text().strip(), 'sk-' + SECRET)

    def test_create_and_update(self):
        self.responses = [(200, {'success': True})]
        self.cli('create', '--name', 'test', '--quota-usd', '0.29', '--group', 'auto', '--apply')
        method, path, _, body = self.calls[0]
        self.assertEqual((method, path, body['remain_quota']), ('POST', '/api/token/', 29))
        self.assertFalse(body['allow_user_quota_query'])
        self.responses = [KEY, dict(KEY, name='new')]
        self.cli('update', '42', '--name', 'new', '--apply')
        self.assertEqual(self.calls[1][:2], ('GET', '/api/token/42'))
        expected = {k: v for k, v in KEY.items() if k not in ('key', 'used_quota', 'status')}
        self.assertEqual(self.calls[2], ('PUT', '/api/token/', {}, dict(expected, name='new')))

    def test_update_stops_without_complete_matching_details(self):
        for row in [dict(KEY, id=7), {k: v for k, v in KEY.items() if k != 'model_limits'}]:
            self.responses = [row]
            self.cli('update', '42', '--name', 'new', '--apply', error=True)
        self.assertEqual([c[0] for c in self.calls], ['GET', 'GET'])

    def test_reject_invalid_reveal_before_creating_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'invalid'
            for value in [None, 'abcd**********wxyz', PAT]:
                self.responses = [dict(key=value)]
                self.cli('reveal', '42', '--out', str(path), error=True)
                self.assertFalse(path.exists())

    def test_expiry_and_restrictions(self):
        self.responses = [None]
        self.cli('create', '--name', 'test', '--unlimited', '--models', 'a, b', '--allow-ips',
                 '192.0.2.1, 192.0.2.16/28', '--expires', '2026-12-01T00:00:00+08:00', '--apply')
        body = self.calls[0][3]
        self.assertEqual(body['expired_time'], 1796054400)
        self.assertEqual(body['allow_ips'], '192.0.2.1\n192.0.2.16/28')
        self.assertEqual(body['model_limits'], 'a,b')
        self.assertTrue(body['model_limits_enabled'] and body['unlimited_quota'])

    def test_status_and_delete(self):
        for action, status in [('enable', 1), ('disable', 2)]:
            self.responses = [dict(KEY, status=status)]
            self.cli(action, '42', '--apply')
            self.assertEqual(self.calls[-1], ('PUT', '/api/token/', {'status_only': ['true']}, {'id': 42, 'status': status}))
        self.responses = [None]
        self.cli('delete', '42', '--apply')
        self.assertEqual(self.calls[-1], ('DELETE', '/api/token/42', {}, None))

    def test_refuse_unsafe_or_invalid_inputs_before_writes(self):
        for args in [('delete', '42'), ('disable', '0', '--apply'), ('reveal', '42'),
                     ('update', '42', '--apply'), ('create', '--name', 'test', '--apply'),
                     ('create', '--name', 'test', '--quota-usd', '0.001', '--apply'),
                     ('logs', '--start', '2026-12-02', '--end', '2026-12-01')]:
            self.cli(*args, error=True)
        os.environ['BEEBRIDGE_PAT'] = 'sk-' + SECRET
        self.cli('balance', error=True)
        self.assertFalse(self.calls)

    def test_errors_no_redirect_no_secret_no_write_retry(self):
        for status in [200, 302, 401, 403, 429, 503]:
            self.responses = [(status, {'success': False, 'message': PAT + SECRET})]
            text = self.cli('keys', error=True)
            if status == 403:
                self.assertIn('api_key:read', text)
        self.responses = [TimeoutError(SECRET)]
        self.cli('delete', '42', '--apply', error=True)
        self.assertEqual(len(self.calls), 7)


if __name__ == '__main__':
    unittest.main()
