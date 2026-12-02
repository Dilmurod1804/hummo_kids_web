import json
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .eskiz_service import EskizSMSService, normalize_uz_phone
from .models import Child, Group, MonthlyInvoice, Payment, SMSLog, User
from .views import collect_real_debtors_for_sms, render_debtor_sms_text


class NormalizeUzPhoneTests(TestCase):
    def test_valid_formats(self):
        self.assertEqual(normalize_uz_phone('+998 (90) 123-45-67'), '998901234567')
        self.assertEqual(normalize_uz_phone('998901234567'), '998901234567')
        self.assertEqual(normalize_uz_phone('90 123 45 67'), '998901234567')
        self.assertEqual(normalize_uz_phone('0901234567'), '998901234567')
        self.assertEqual(normalize_uz_phone('00998991112233'), '998991112233')

    def test_invalid_formats(self):
        self.assertIsNone(normalize_uz_phone(''))
        self.assertIsNone(normalize_uz_phone(None))
        self.assertIsNone(normalize_uz_phone('12345'))
        self.assertIsNone(normalize_uz_phone('79012345678'))


@override_settings(
    ESKIZ_EMAIL='test@humokids.uz',
    ESKIZ_PASSWORD='secret-password',
    ESKIZ_FROM='4546',
    ESKIZ_BASE_URL='https://notify.eskiz.uz/api',
)
class EskizServiceTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch('kindergarten.eskiz_service.requests.post')
    def test_login_cache_and_send_sms(self, mock_post):
        login_resp = MagicMock(status_code=200)
        login_resp.json.return_value = {'data': {'token': 'tok-1'}}

        sms_resp = MagicMock(status_code=200)
        sms_resp.json.return_value = {'id': 'abc-123', 'status': 'waiting', 'message': 'Waiting for SMS provider'}

        mock_post.side_effect = [login_resp, sms_resp]

        svc = EskizSMSService()
        result = svc.send_sms('+998 90 123 45 67', 'Salom')

        self.assertTrue(result['success'])
        self.assertEqual(result['phone'], '998901234567')
        self.assertEqual(result['eskiz_id'], 'abc-123')
        self.assertEqual(cache.get(EskizSMSService.TOKEN_CACHE_KEY), 'tok-1')
        self.assertEqual(mock_post.call_count, 2)

    @patch('kindergarten.eskiz_service.requests.post')
    def test_auto_relogin_on_401(self, mock_post):
        cache.set(EskizSMSService.TOKEN_CACHE_KEY, 'expired-token', timeout=300)

        expired_resp = MagicMock(status_code=401)
        expired_resp.json.return_value = {'message': 'Token has expired'}

        relogin_resp = MagicMock(status_code=200)
        relogin_resp.json.return_value = {'data': {'token': 'fresh-token'}}

        retry_sms_resp = MagicMock(status_code=200)
        retry_sms_resp.json.return_value = {'id': 'retry-999', 'status': 'waiting', 'message': 'OK'}

        mock_post.side_effect = [expired_resp, relogin_resp, retry_sms_resp]

        svc = EskizSMSService()
        result = svc.send_sms('901234567', 'Test retry')

        self.assertTrue(result['success'])
        self.assertEqual(result['eskiz_id'], 'retry-999')
        self.assertEqual(cache.get(EskizSMSService.TOKEN_CACHE_KEY), 'fresh-token')
        self.assertEqual(mock_post.call_count, 3)


@override_settings(
    ESKIZ_EMAIL='test@humokids.uz',
    ESKIZ_PASSWORD='secret-password',
    ESKIZ_FROM='4546',
    ESKIZ_BASE_URL='https://notify.eskiz.uz/api',
)
class BulkDebtorsSMSTests(TestCase):
    def setUp(self):
        cache.clear()
        self.director = User.objects.create_user(
            username='director_sms',
            password='password123',
            role='DIRECTOR',
            is_staff=True,
        )
        self.group = Group.objects.create(name='Yulduzcha', monthly_fee=Decimal('2000000.00'))

        # Siblings sharing the same parent phone in two different formats
        self.child1 = Child.objects.create(
            first_name='Ali',
            last_name='Valiyev',
            birth_date=date(2022, 5, 1),
            group=self.group,
            parent_full_name='Vali Aliyev',
            parent_phone='+998 (90) 111-22-33',
        )
        self.child2 = Child.objects.create(
            first_name='Zuhra',
            last_name='Valiyeva',
            birth_date=date(2023, 3, 10),
            group=self.group,
            parent_full_name='Vali Aliyev',
            parent_phone='901112233',
        )
        # Child with active 3-month advance payment (Oct..Dec 2026) -> NOT debtor in Dec 2026, debtor in Jan 2027
        self.child_prepaid = Child.objects.create(
            first_name='Sardor',
            last_name='Karimov',
            birth_date=date(2022, 1, 15),
            group=self.group,
            parent_full_name='Karim Aka',
            parent_phone='+998912223344',
        )
        # Fully paid child -> excluded
        self.child_paid = Child.objects.create(
            first_name='Madina',
            last_name='Saidova',
            birth_date=date(2022, 7, 20),
            group=self.group,
            parent_full_name='Saida Opa',
            parent_phone='+998933334455',
        )
        # Mahalla child -> excluded
        self.child_mahalla = Child.objects.create(
            first_name='Jasur',
            last_name='Toshmatov',
            birth_date=date(2022, 8, 1),
            group=self.group,
            parent_full_name='Toshmat',
            parent_phone='+998944445566',
            is_mahalla=True,
        )
        # Child with invalid phone -> skipped
        self.child_bad_phone = Child.objects.create(
            first_name='Bekzod',
            last_name='Xolmatov',
            birth_date=date(2022, 9, 1),
            group=self.group,
            parent_full_name='Xolmat',
            parent_phone='123',
        )

        # Invoices for Dec 2026
        MonthlyInvoice.objects.create(
            child=self.child1, month=12, year=2026,
            base_fee=Decimal('2000000.00'), paid_amount=Decimal('500000.00'),
        )  # remaining: 1,500,000
        MonthlyInvoice.objects.create(
            child=self.child2, month=12, year=2026,
            base_fee=Decimal('2000000.00'), paid_amount=Decimal('0.00'),
        )  # remaining: 2,000,000 -> combined for 998901112233 = 3,500,000

        # Advance payment for child_prepaid starting Oct 2026 for 3 months (Oct, Nov, Dec 2026)
        oct_inv = MonthlyInvoice.objects.create(
            child=self.child_prepaid, month=10, year=2026,
            base_fee=Decimal('2000000.00'),
        )
        Payment.objects.create(
            invoice=oct_inv,
            amount=Decimal('6000000.00'),
            payment_method='CARD',
            duration_months=3,
            recorded_by=self.director,
        )
        # Even if an unpaid invoice exists for Dec 2026, child_prepaid is exempt in Dec 2026
        MonthlyInvoice.objects.create(
            child=self.child_prepaid, month=12, year=2026,
            base_fee=Decimal('2000000.00'), paid_amount=Decimal('0.00'),
        )
        # In Jan 2027, prepaid period has expired -> IS a real debtor!
        MonthlyInvoice.objects.create(
            child=self.child_prepaid, month=1, year=2027,
            base_fee=Decimal('2000000.00'), paid_amount=Decimal('0.00'),
        )

        # Fully paid child in Dec 2026
        MonthlyInvoice.objects.create(
            child=self.child_paid, month=12, year=2026,
            base_fee=Decimal('2000000.00'), paid_amount=Decimal('2000000.00'),
        )
        # Mahalla child in Dec 2026
        MonthlyInvoice.objects.create(
            child=self.child_mahalla, month=12, year=2026,
            base_fee=Decimal('2000000.00'),
        )
        # Bad phone child in Dec 2026
        MonthlyInvoice.objects.create(
            child=self.child_bad_phone, month=12, year=2026,
            base_fee=Decimal('1000000.00'), paid_amount=Decimal('0.00'),
        )

    def test_collect_real_debtors_dedup_and_prepaid(self):
        res_dec = collect_real_debtors_for_sms(12, 2026)
        self.assertEqual(len(res_dec['recipients']), 1)
        rec = res_dec['recipients'][0]
        self.assertEqual(rec['phone'], '998901112233')
        self.assertEqual(rec['children'], ['Ali Valiyev', 'Zuhra Valiyeva'])
        self.assertEqual(rec['debt'], Decimal('3500000.00'))
        self.assertEqual(len(res_dec['skipped']), 1)
        self.assertEqual(res_dec['skipped'][0]['children'], ['Bekzod Xolmatov'])

        # Jan 2027: child_prepaid's 3-month advance (Oct-Dec 2026) has expired -> included!
        res_jan = collect_real_debtors_for_sms(1, 2027)
        self.assertEqual(len(res_jan['recipients']), 1)
        self.assertEqual(res_jan['recipients'][0]['phone'], '998912223344')
        self.assertEqual(res_jan['recipients'][0]['debt'], Decimal('2000000.00'))

    def test_template_rendering(self):
        text = render_debtor_sms_text(
            "Farzandingiz {child} ({month}): {debt} so'm qarz.",
            ['Ali Valiyev', 'Zuhra Valiyeva'],
            Decimal('3500000.00'),
            'Dekabr 2026',
        )
        self.assertEqual(
            text,
            "Farzandingiz Ali Valiyev, Zuhra Valiyeva (Dekabr 2026): 3 500 000 so'm qarz.",
        )

    @patch('kindergarten.eskiz_service.requests.post')
    def test_preview_and_send_endpoints_with_logs(self, mock_post):
        login_resp = MagicMock(status_code=200)
        login_resp.json.return_value = {'data': {'token': 'test-token'}}
        sms_resp = MagicMock(status_code=200)
        sms_resp.json.return_value = {'id': 'msg-777', 'status': 'waiting', 'message': 'OK'}
        mock_post.side_effect = [login_resp, sms_resp]

        client = Client()
        client.force_login(self.director)

        preview_res = client.get(reverse('debtors_sms_preview_api'), {'month': 12, 'year': 2026})
        self.assertEqual(preview_res.status_code, 200)
        pdata = preview_res.json()
        self.assertTrue(pdata['success'])
        self.assertEqual(pdata['unique_recipients_count'], 1)
        self.assertEqual(pdata['total_debtor_children'], 3)  # child1 + child2 + child_bad_phone
        self.assertEqual(pdata['skipped_count'], 1)
        self.assertTrue(pdata['eskiz_configured'])

        send_res = client.post(
            reverse('send_debtors_sms_api'),
            data=json.dumps({
                'month': 12,
                'year': 2026,
                'message_template': "Hurmatli ota-ona! {child} uchun {month} oyi qarz: {debt} so'm.",
            }),
            content_type='application/json',
        )
        self.assertEqual(send_res.status_code, 200)
        sdata = send_res.json()
        self.assertTrue(sdata['success'])
        self.assertEqual(sdata['sent_count'], 1)
        self.assertEqual(sdata['failed_count'], 0)
        self.assertEqual(sdata['skipped_count'], 1)
        self.assertEqual(SMSLog.objects.count(), 2)

        sent_log = SMSLog.objects.get(status='SENT')
        self.assertEqual(sent_log.phone, '998901112233')
        self.assertEqual(sent_log.debt_amount, Decimal('3500000.00'))
        self.assertEqual(sent_log.provider_message_id, 'msg-777')
        self.assertIn('Ali Valiyev, Zuhra Valiyeva', sent_log.message)
        self.assertIn('3 500 000', sent_log.message)
        self.assertEqual(sent_log.children.count(), 2)
