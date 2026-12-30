import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from PKCYsManage import main as app_module


class PersistenceRegressionTests(unittest.TestCase):
    def test_failed_save_does_not_mutate_request_state(self):
        audio_colors = {'Voice': {'list': []}}
        with patch.object(app_module, 'save_json_file', side_effect=OSError('simulated storage failure')):
            with self.assertRaises(OSError):
                app_module.add_category(audio_colors, 'New', 'no', '1', '', '', '', 'fish.audio')
        self.assertEqual(audio_colors, {'Voice': {'list': []}})

    def test_successful_add_is_persisted_before_state_commit(self):
        audio_colors = {'Voice': {'list': []}}
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(app_module, 'JSON_FILE', os.path.join(directory, 'ys.json')):
                result = app_module.add_category(audio_colors, 'New', 'no', '1', '', '', '', 'fish.audio')
                self.assertIn('已添加', result)
                self.assertIn('New', audio_colors)
                persisted = app_module.read_json_file(app_module.JSON_FILE)
                self.assertIn('New', persisted)

    def test_import_validator_rejects_malformed_voice_fields(self):
        self.assertFalse(app_module._validate_voice_library({'Voice': {'list': [{'name': 'x', 'vid': 12}]}}))
        self.assertTrue(app_module._validate_voice_library({
            'Voice': {
                'token': 'no', 'sort': '1', 'desc': '', 'url': '', 'alias': '', 'type': 'fish.audio',
                'list': [{'name': 'Voice 1', 'desc': 'description', 'img': '', 'vid': 'voice-id'}],
            }
        }))

    def test_local_backup_can_be_downloaded(self):
        with tempfile.TemporaryDirectory() as directory:
            data_file = os.path.join(directory, 'ys.json')
            with open(data_file, 'w', encoding='utf-8') as handle:
                handle.write('{"Voice": {"list": []}}')
            with patch.object(app_module, 'DATA_DIR', directory), patch.object(app_module, 'JSON_FILE', data_file):
                filename = app_module.backup_json_file(data_file)
                app_module.app.config.update(TESTING=True)
                client = app_module.app.test_client()
                settings = {'PKC_USER': 'test-user', 'PKC_PASSWORD': 'test-password'}
                with client.session_transaction() as session:
                    session['username'] = settings['PKC_USER']
                    session['_auth_fingerprint'] = app_module._auth_session_fingerprint(settings)
                with patch.object(app_module, 'get_system_settings', return_value={
                    'PKC_TITLE': 'Test', 'PKC_USER': settings['PKC_USER'],
                    'PKC_PASSWORD': settings['PKC_PASSWORD'], 'PKC_MY': ''
                }):
                    response = client.get('/backup/' + filename)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b'"Voice"', response.data)
                response.close()

    def test_blob_writes_include_etag_precondition(self):
        with patch.object(app_module, '_blob_credentials', return_value=('test-token', 'test-store')):
            with patch.object(app_module.urllib.request, 'urlopen', return_value=object()) as urlopen:
                app_module._blob_request(path='pkc/ys.json', method='PUT', body=b'{}', if_match='"etag-1"')
        outgoing_request = urlopen.call_args.args[0]
        self.assertEqual(outgoing_request.get_header('X-if-match'), '"etag-1"')

    def test_etag_conflict_is_reported_as_retry_not_success(self):
        conflict = urllib.error.HTTPError('https://blob.invalid', 412, 'precondition', {}, None)
        with self.assertLogs(app_module.app.logger, level='INFO'):
            result = app_module._run_dashboard_action(lambda: (_ for _ in ()).throw(conflict))
        self.assertIn('未覆盖', result)
        self.assertIn('重试', result)


class RequestSecurityRegressionTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.settings_patch = patch.object(app_module, 'get_system_settings', return_value={
            'PKC_TITLE': 'Test', 'PKC_USER': 'test-user', 'PKC_PASSWORD': 'test-password', 'PKC_MY': ''
        })
        self.settings_mock = self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)

    def _csrf_from(self, response):
        marker = b'name="csrf_token" value="'
        start = response.data.index(marker) + len(marker)
        end = response.data.index(b'"', start)
        return response.data[start:end].decode()

    def test_login_requires_csrf_and_sets_secure_cookie_flags(self):
        page = self.client.get('/')
        self.assertEqual(page.status_code, 200)
        token = self._csrf_from(page)
        rejected = self.client.post('/login', data={'username': 'test-user', 'password': 'test-password'})
        self.assertEqual(rejected.status_code, 302)
        accepted = self.client.post('/login', data={
            'username': 'test-user', 'password': 'test-password', 'csrf_token': token
        })
        self.assertEqual(accepted.status_code, 302)
        self.assertTrue(app_module.app.config['SESSION_COOKIE_HTTPONLY'])
        self.assertEqual(app_module.app.config['SESSION_COOKIE_SAMESITE'], 'Lax')

    def test_dashboard_rejects_post_without_csrf(self):
        login_page = self.client.get('/')
        token = self._csrf_from(login_page)
        self.client.post('/login', data={'username': 'test-user', 'password': 'test-password', 'csrf_token': token})
        response = self.client.post('/dashboard', data={'action': 'add_category', 'name': 'NotSaved'})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(b'NotSaved', response.data)

    def test_credential_change_invalidates_existing_session(self):
        login_page = self.client.get('/')
        token = self._csrf_from(login_page)
        accepted = self.client.post('/login', data={
            'username': 'test-user', 'password': 'test-password', 'csrf_token': token
        })
        self.assertEqual(accepted.status_code, 302)

        self.settings_mock.return_value = {
            'PKC_TITLE': 'Test', 'PKC_USER': 'new-user', 'PKC_PASSWORD': 'new-password', 'PKC_MY': ''
        }
        response = self.client.get('/dashboard')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, '/')
        with self.client.session_transaction() as session:
            self.assertNotIn('username', session)

    def test_settings_save_does_not_require_voice_library_read(self):
        login_page = self.client.get('/')
        token = self._csrf_from(login_page)
        self.client.post('/login', data={
            'username': 'test-user', 'password': 'test-password', 'csrf_token': token
        })
        with self.client.session_transaction() as session:
            token = session['_csrf_token']
        with patch.object(app_module, 'read_json_file', side_effect=OSError('voice store unavailable')) as read:
            with patch.object(app_module, 'save_system_settings') as save:
                response = self.client.post('/dashboard', data={
                    'csrf_token': token,
                    'action': 'save_settings',
                    'PKC_TITLE': 'Test Updated',
                    'PKC_USER': 'test-user',
                    'PKC_PASSWORD': '',
                    'PKC_MY': '',
                })
        self.assertEqual(response.status_code, 302)
        self.assertIn('tab=settings', response.location)
        save.assert_called_once()
        read.assert_not_called()


if __name__ == '__main__':
    unittest.main()
