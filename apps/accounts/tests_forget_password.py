"""
忘记密码：强制短信验证码 + 重置后踢掉旧会话
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.urls import reverse

User = get_user_model()


class ForgetPasswordSmsRequiredTest(TestCase):
    """无有效短信验证码不可改密；有码可改密并失效旧 Session"""

    def setUp(self):
        self.client = Client()
        self.phone = '13900139099'
        self.old_password = 'oldpass123'
        self.new_password = 'newpass456'
        self.user = User.objects.create_user(
            phone=self.phone,
            username='forget_pwd_user',
            user_type='customer',
            password=self.old_password,
            is_approved=True,
        )
        self.url = reverse('forget_password')

    def _post(self, **overrides):
        data = {
            'account_type': 'customer',
            'phone': self.phone,
            'verify_code': '123456',
            'new_password': self.new_password,
            'new_password_confirm': self.new_password,
        }
        data.update(overrides)
        return self.client.post(self.url, data)

    def test_get_with_portal_preselects_account_type(self):
        resp = self.client.get(self.url + '?portal=merchant')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="account_type"')
        self.assertContains(resp, 'value="merchant"', html=False)

    def test_reset_without_verify_code_keeps_password(self):
        resp = self._post(verify_code='')
        self.assertEqual(resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))
        self.assertFalse(self.user.check_password(self.new_password))

    @patch('utils.sms.verify_sms_code', return_value=False)
    def test_reset_with_wrong_code_keeps_password(self, _mock_verify):
        resp = self._post(verify_code='000000')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '验证码错误或已过期')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))

    @patch('utils.sms.verify_sms_code', return_value=True)
    def test_reset_with_valid_code_updates_password(self, mock_verify):
        resp = self._post()
        self.assertEqual(resp.status_code, 302)
        self.assertIn('portal=customer', resp.url)
        mock_verify.assert_called_once_with(self.phone, '123456')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.new_password))
        self.assertFalse(self.user.check_password(self.old_password))

    @patch('utils.sms.verify_sms_code', return_value=True)
    def test_reset_flushes_existing_sessions(self, _mock_verify):
        from django.conf import settings

        logged_in = self.client.login(phone=self.phone, password=self.old_password)
        self.assertTrue(logged_in)
        session_key = self.client.session.session_key
        self.assertTrue(Session.objects.filter(session_key=session_key).exists())

        other = Client()
        resp = other.post(self.url, {
            'account_type': 'customer',
            'phone': self.phone,
            'verify_code': '123456',
            'new_password': self.new_password,
            'new_password_confirm': self.new_password,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())

        stale = Client()
        stale.cookies[settings.SESSION_COOKIE_NAME] = session_key
        protected = stale.get(reverse('profile'))
        self.assertIn(protected.status_code, [301, 302])
        location = protected.get('Location', '')
        self.assertTrue(
            'login' in location.lower() or location.endswith('/'),
            msg=f'expected redirect to login, got {location!r}',
        )