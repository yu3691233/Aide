"""Project-scoped mobile OpenCode adapter; every upstream call is mocked."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'server'))
from routes import oc_web_routes


class MobileOpenCodeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = str(Path(self.temp.name) / 'project')
        self.other = str(Path(self.temp.name) / 'other')
        Path(self.project).mkdir()
        Path(self.other).mkdir()
        self.settings = {'projects': [{'path': self.project}], 'current_project': self.project,
                         'opencode_web_port': 4123, 'opencode_web_username': 'test-user',
                         'opencode_web_password': 'test-password'}
        app = Flask(__name__)
        app.register_blueprint(oc_web_routes.oc_web_bp)
        self.client = app.test_client()
        self.upstream = Mock()
        for item in [patch.object(oc_web_routes, 'safe_read_json', return_value=self.settings),
                     patch.object(oc_web_routes.requests, 'request', self.upstream)]:
            item.start()
            self.addCleanup(item.stop)
        self.session = {'id': 'ses_demo', 'title': '会话标题', 'directory': self.project, 'time': {'updated': 123},
                        'secret': 'must-not-return'}

    def response(self, body, status=200):
        return Mock(status_code=status, json=Mock(return_value=body))

    def get_list(self, project=None):
        return self.client.get('/api/mobile/opencode/sessions', query_string={'project': project or self.project})

    def test_list_filters_other_projects_and_keeps_auth_on_pc(self):
        self.upstream.return_value = self.response([self.session, {**self.session, 'id': 'ses_other', 'directory': self.other}])
        response = self.get_list()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['sessions'], [{'id': 'ses_demo', 'title': '会话标题', 'updated_at': 123}])
        args, kwargs = self.upstream.call_args
        self.assertEqual(args, ('GET', 'http://127.0.0.1:4123/session'))
        self.assertEqual(kwargs['auth'], ('test-user', 'test-password'))
        self.assertEqual(kwargs['headers'], {'x-opencode-directory': self.project})
        self.assertEqual(kwargs['params'], {'directory': self.project, 'roots': 'true'})
        self.assertEqual(kwargs['allow_redirects'], False)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn('test-password', response.get_data(as_text=True))

    def test_unconfigured_project_never_contacts_upstream(self):
        self.assertEqual(self.get_list(self.other).status_code, 400)
        self.assertEqual(self.client.post('/api/mobile/opencode/sessions', json={'project': self.other}).status_code, 400)
        self.upstream.assert_not_called()

    def test_missing_project_and_malformed_body_are_rejected(self):
        self.assertEqual(self.client.get('/api/mobile/opencode/sessions').status_code, 400)
        self.assertEqual(self.client.post('/api/mobile/opencode/sessions', json=[1]).status_code, 400)
        self.upstream.assert_not_called()

    def test_new_session_is_empty_and_ignores_instruction_fields(self):
        self.upstream.return_value = self.response(self.session)
        response = self.client.post('/api/mobile/opencode/sessions', json={'project': self.project, 'title': '新标题', 'text': 'must-not-send', 'model': 'must-not-select'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.upstream.call_count, 1)
        args, kwargs = self.upstream.call_args
        self.assertEqual(args[0], 'POST')
        self.assertEqual(kwargs['json'], {'title': '新标题'})
        self.assertNotIn('directory', kwargs['json'])
        self.assertNotIn('secret', response.get_data(as_text=True))

    def test_detail_checks_project_before_reading_messages(self):
        self.upstream.return_value = self.response({**self.session, 'directory': self.other})
        response = self.client.get('/api/mobile/opencode/sessions/ses_demo', query_string={'project': self.project})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.upstream.call_count, 1)

    def test_detail_returns_only_last_thirty_text_records(self):
        rows = [{'info': {'role': 'assistant'}, 'parts': [{'type': 'text', 'text': str(index)}, {'type': 'tool', 'text': 'must-not-return'}]} for index in range(40)]
        self.upstream.side_effect = [self.response(self.session), self.response(rows)]
        response = self.client.get('/api/mobile/opencode/sessions/ses_demo', query_string={'project': self.project})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json['messages']), 30)
        self.assertEqual(response.json['messages'][0], {'role': 'assistant', 'text': '10'})
        self.assertNotIn('must-not-return', response.get_data(as_text=True))

    def test_bad_session_id_is_rejected_before_upstream(self):
        response = self.client.get('/api/mobile/opencode/sessions/bad:id', query_string={'project': self.project})
        self.assertEqual(response.status_code, 400)
        self.upstream.assert_not_called()

    def test_auth_failure_returns_configuration_hint(self):
        self.upstream.return_value = self.response({'error': 'sensitive upstream data'}, 401)
        response = self.get_list()
        self.assertEqual(response.status_code, 409)
        self.assertIn('认证失败', response.json['error'])
        self.assertNotIn('sensitive', response.get_data(as_text=True))

    def test_upstream_failure_does_not_disclose_connection_or_credentials(self):
        self.upstream.side_effect = requests.ConnectionError('secret http://test-user:test-password@127.0.0.1')
        response = self.get_list()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('test-password', response.get_data(as_text=True))
        self.assertNotIn('127.0.0.1', response.get_data(as_text=True))

    def test_redirect_is_not_followed_or_returned(self):
        self.upstream.return_value = self.response({'url': 'http://localhost:4123'}, 302)
        response = self.get_list()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('localhost', response.get_data(as_text=True))

    def test_invalid_port_never_contacts_upstream(self):
        self.settings['opencode_web_port'] = 'bad-port'
        self.assertEqual(self.get_list().status_code, 400)
        self.upstream.assert_not_called()

    def test_non_json_response_is_reported_without_raw_body(self):
        self.upstream.return_value = Mock(status_code=200, json=Mock(side_effect=ValueError('sensitive raw body')))
        response = self.get_list()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('sensitive', response.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
