from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import Client as WebClient, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from kindergarten.models import (
    ChatMessage,
    Child,
    Group,
    MonthlyInvoice,
    Payment,
    User,
)
from .models import (
    DailyActivity,
    DailyFoodMenu,
    MobileNotification,
)


@override_settings(
    ESKIZ_EMAIL='test@humokids.uz',
    ESKIZ_PASSWORD='secret',
    ESKIZ_FROM='4546',
    DEBUG=True,
)
class MobileRestAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

        self.director = User.objects.create_user(
            username='api_director',
            password='password123',
            role='DIRECTOR',
            first_name='Admin',
            last_name='Direktor',
            phone_number='+998901000001',
            is_staff=True,
            is_superuser=True,
        )
        self.teacher = User.objects.create_user(
            username='api_teacher',
            password='password123',
            role='TEACHER',
            first_name='Mohira',
            last_name='Karimova',
            phone_number='+998901000002',
            is_staff=False,
        )

        self.group1 = Group.objects.create(
            name='Yulduzcha',
            monthly_fee=Decimal('2000000.00'),
            primary_teacher=self.teacher,
        )
        self.group2 = Group.objects.create(
            name='Quyoshcha',
            monthly_fee=Decimal('2200000.00'),
        )

        self.child_a1 = Child.objects.create(
            first_name='Amirbek',
            last_name='Valiyev',
            birth_date=date(2022, 4, 10),
            group=self.group1,
            parent_full_name='Vali Aliyev',
            parent_phone='+998 (90) 111-22-33',
        )
        self.child_a2 = Child.objects.create(
            first_name='Yasmina',
            last_name='Valiyeva',
            birth_date=date(2023, 6, 15),
            group=self.group1,
            parent_full_name='Vali Aliyev',
            parent_phone='901112233',
        )
        self.child_b = Child.objects.create(
            first_name='Sardor',
            last_name='Karimov',
            birth_date=date(2022, 8, 20),
            group=self.group2,
            parent_full_name='Karim Aka',
            parent_phone='+998912223344',
        )

        today = timezone.localdate()
        self.inv_a1 = MonthlyInvoice.objects.create(
            child=self.child_a1,
            month=today.month,
            year=today.year,
            base_fee=Decimal('2000000.00'),
            paid_amount=Decimal('0.00'),
        )
        self.inv_b = MonthlyInvoice.objects.create(
            child=self.child_b,
            month=today.month,
            year=today.year,
            base_fee=Decimal('2200000.00'),
            paid_amount=Decimal('0.00'),
        )

        DailyFoodMenu.objects.create(
            date=today,
            group=self.group1,
            meal_type='Ertalabki nonushta',
            time='08:30',
            title="Sutli bo'tqa",
            calories='280 kkal',
        )
        DailyActivity.objects.create(
            date=today,
            group=self.group1,
            time='10:00',
            title='Rasm chizish',
            teacher_name='Mohira Karimova',
            status='completed',
        )

    def _authenticate_parent_via_otp(self, phone='+998901112233'):
        with patch('kindergarten.eskiz_service.requests.post') as mock_post:
            login_resp = MagicMock(status_code=200)
            login_resp.json.return_value = {'data': {'token': 'mock-token'}}
            sms_resp = MagicMock(status_code=200)
            sms_resp.json.return_value = {'id': 'sms-1', 'status': 'waiting', 'message': 'OK'}
            mock_post.side_effect = [login_resp, sms_resp]

            with patch('api.views.random.randint', return_value=4829):
                send_res = self.client.post('/api/v1/auth/send-otp', {'phone': phone}, format='json')
            self.assertEqual(send_res.status_code, 200, send_res.data)

        verify_res = self.client.post('/api/v1/auth/verify-otp', {'phone': phone, 'code': '4829'}, format='json')
        self.assertEqual(verify_res.status_code, 200, verify_res.data)
        return verify_res.data

    def test_otp_jwt_pin_profile_and_logout_flow(self):
        self.assertEqual(
            self.client.post('/api/v1/auth/send-otp', {'phone': '+998999999999'}, format='json').status_code,
            404,
        )

        auth_data = self._authenticate_parent_via_otp('+998901112233')
        self.assertEqual(auth_data['user']['role'], 'parent')
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {auth_data['access_token']}")

        # Set & Verify PIN
        self.assertEqual(self.client.post('/api/v1/auth/set-pin', {'pin': '2580'}, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/v1/auth/verify-pin', {'pin': '1111'}, format='json').status_code, 400)
        ok_pin = self.client.post('/api/v1/auth/verify-pin', {'pin': '2580'}, format='json')
        self.assertEqual(ok_pin.status_code, 200)
        self.assertTrue(ok_pin.data['valid'])

        # Profile GET & PUT
        me_res = self.client.get('/api/v1/auth/me')
        self.assertEqual(me_res.status_code, 200)
        self.assertTrue(me_res.data['has_pin'])

        upd_res = self.client.put(
            '/api/v1/auth/profile/update',
            {'name': 'Valijon Aliyev', 'biometric_enabled': True},
            format='json',
        )
        self.assertEqual(upd_res.status_code, 200)
        self.assertTrue(upd_res.data['biometric_enabled'])

        # Refresh & Logout
        ref_res = self.client.post(
            '/api/v1/auth/refresh-token',
            {'refresh_token': auth_data['refresh_token']},
            format='json',
        )
        self.assertEqual(ref_res.status_code, 200)
        new_access = ref_res.data['access_token']
        new_refresh = ref_res.data['refresh_token']

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {new_access}")
        self.assertEqual(self.client.post('/api/v1/auth/logout', {'refresh': new_refresh}, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/v1/auth/refresh-token', {'refresh': new_refresh}, format='json').status_code, 401)

    def test_director_and_teacher_password_login_and_private_director_chat(self):
        self.assertEqual(
            self.client.post('/api/v1/auth/login', {'username': 'api_director', 'password': 'wrong'}, format='json').status_code,
            401,
        )

        dir_res = self.client.post(
            '/api/v1/auth/login',
            {'username': 'api_director', 'password': 'password123'},
            format='json',
        )
        self.assertEqual(dir_res.status_code, 200)
        self.assertEqual(dir_res.data['user']['role'], 'admin')

        t_res = self.client.post(
            '/api/v1/auth/login',
            {'username': 'api_teacher', 'password': 'password123'},
            format='json',
        )
        self.assertEqual(t_res.status_code, 200)
        self.assertEqual(t_res.data['user']['role'], 'teacher')

        # Parent sees dedicated Director private chat
        parent_auth = self._authenticate_parent_via_otp('+998901112233')
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {parent_auth['access_token']}")
        chats = self.client.get('/api/v1/messages/chats')
        self.assertEqual(chats.status_code, 200)
        self.assertTrue(any('direktor' in c['role'].lower() for c in chats.data))

        director_room = next(c['id'] for c in chats.data if 'direktor' in c['role'].lower())
        send_res = self.client.post(f'/api/v1/messages/chats/{director_room}/send', {'text': 'Salom Direktor!'}, format='json')
        self.assertEqual(send_res.status_code, 201)

        # Teacher cannot read parent-director private chat -> 403
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {t_res.data['access_token']}")
        self.assertEqual(self.client.get(f'/api/v1/messages/chats/{director_room}/messages').status_code, 403)

        # Director CAN read parent-director private chat -> 200
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {dir_res.data['access_token']}")
        dir_msgs = self.client.get(f'/api/v1/messages/chats/{director_room}/messages')
        self.assertEqual(dir_msgs.status_code, 200)
        self.assertEqual(len(dir_msgs.data), 1)

    def test_parent_children_payments_notifications_and_isolation(self):
        auth_data = self._authenticate_parent_via_otp('+998901112233')
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {auth_data['access_token']}")

        ch_list = self.client.get('/api/v1/children')
        self.assertEqual(ch_list.status_code, 200)
        self.assertIsInstance(ch_list.data, list)
        self.assertEqual(len(ch_list.data), 2)
        self.assertEqual(self.client.get(f'/api/v1/children/{self.child_b.id}').status_code, 404)

        self.assertEqual(self.client.get(f'/api/v1/children/{self.child_a1.id}/daily-report').status_code, 200)
        self.assertEqual(len(self.client.get(f'/api/v1/children/{self.child_a1.id}/food-menu').data), 1)
        self.assertEqual(len(self.client.get(f'/api/v1/children/{self.child_a1.id}/activities').data), 1)
        self.assertEqual(self.client.get(f'/api/v1/children/{self.child_a1.id}/moments').status_code, 200)

        # Invoices, Card, Pay, Receipt
        self.assertEqual(len(self.client.get('/api/v1/payments/invoices').data), 1)
        card_res = self.client.post(
            '/api/v1/payments/cards/add',
            {'card_number': '9860123456784321', 'expire_date': '12/28', 'card_holder': 'VALI ALIYEV'},
            format='json',
        )
        self.assertEqual(card_res.status_code, 201)
        card_id = card_res.data['id']

        pay_res = self.client.post(
            '/api/v1/payments/pay',
            {'invoice_id': self.inv_a1.id, 'card_id': card_id, 'provider': 'Payme'},
            format='json',
        )
        self.assertEqual(pay_res.status_code, 201)
        self.assertEqual(Payment.objects.filter(invoice=self.inv_a1).count(), 1)
        self.assertEqual(self.client.get(f"/api/v1/payments/receipts/{pay_res.data['receipt_id']}").status_code, 200)
        self.assertEqual(self.client.delete(f'/api/v1/payments/cards/{card_id}').status_code, 200)

        # Notifications
        self.assertGreaterEqual(len(self.client.get('/api/v1/notifications').data), 1)
        self.assertEqual(self.client.post('/api/v1/notifications/read-all').status_code, 200)

    def test_web_portal_management_sections_and_clean_swagger(self):
        self._authenticate_parent_via_otp('+998901112233')

        web = WebClient()
        web.force_login(self.director)
        for url in [
            '/mobile-app/',
            '/mobile-app/daily-reports/',
            '/mobile-app/food-menu/',
            '/mobile-app/activities/',
            '/mobile-app/moments/',
            '/mobile-app/notifications/',
            '/mobile-app/parent-chat/',
            '/mobile-app/users-sms/',
        ]:
            self.assertEqual(web.get(url).status_code, 200, url)

        # Save report & send notification from website
        self.assertEqual(
            web.post('/mobile-app/daily-reports/', {
                'child_id': self.child_a1.id,
                'date': timezone.localdate().strftime('%Y-%m-%d'),
                'mood': "A'lo",
                'sleep_duration': '2 soat',
                'meals_score': '100%',
                'activities_completed': '5 ta',
                'teacher_comment': 'Juda faol!',
                'notify_parent': 'on',
            }).status_code,
            302,
        )
        self.assertTrue(MobileNotification.objects.filter(child=self.child_a1, notification_type='report').exists())

        # Swagger & clean schema count (exact mobile app endpoints only)
        self.assertEqual(self.client.get('/api/docs/').status_code, 200)
        schema = self.client.get('/api/schema/')
        self.assertEqual(schema.status_code, 200)
        body = schema.content.decode('utf-8')
        self.assertIn('/api/v1/auth/send-otp/', body)
        self.assertIn('/api/v1/auth/login/', body)
        self.assertNotIn('/api/v1/finance/expenses/', body)
        self.assertNotIn('/api/v1/sms-logs/', body)
