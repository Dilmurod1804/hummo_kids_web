import base64
import hashlib
import logging
import time
import urllib.parse
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from kindergarten.models import MonthlyInvoice, Payment
from .models import MobileNotification, PaymentGatewayTransaction

logger = logging.getLogger(__name__)


def is_payme_configured() -> bool:
    return bool(getattr(settings, 'PAYME_MERCHANT_ID', '') and getattr(settings, 'PAYME_SECRET_KEY', ''))


def is_click_configured() -> bool:
    return bool(
        getattr(settings, 'CLICK_MERCHANT_ID', '')
        and getattr(settings, 'CLICK_SERVICE_ID', '')
        and getattr(settings, 'CLICK_SECRET_KEY', '')
    )


def build_payme_checkout_url(invoice: MonthlyInvoice, amount_uzs: Decimal, return_url: str = '') -> str:
    """
    Rasmiy Payme checkout URL yaratadi:
    https://checkout.paycom.uz/{base64("m=<merchant_id>;ac.invoice_id=<id>;a=<tiyin>;c=<return_url>")}
    """
    merchant_id = getattr(settings, 'PAYME_MERCHANT_ID', '')
    amount_tiyin = int(Decimal(amount_uzs) * 100)
    parts = [
        f"m={merchant_id}",
        f"ac.invoice_id={invoice.id}",
        f"a={amount_tiyin}",
    ]
    if return_url:
        parts.append(f"c={return_url}")
    encoded = base64.b64encode(";".join(parts).encode('utf-8')).decode('utf-8')
    base_url = getattr(settings, 'PAYME_CHECKOUT_URL', 'https://checkout.paycom.uz')
    return f"{base_url}/{encoded}"


def build_click_checkout_url(invoice: MonthlyInvoice, amount_uzs: Decimal, return_url: str = '') -> str:
    """
    Rasmiy Click checkout URL yaratadi:
    https://my.click.uz/services/pay?service_id=...&merchant_id=...&amount=...&transaction_param=...
    """
    params = {
        'service_id': getattr(settings, 'CLICK_SERVICE_ID', ''),
        'merchant_id': getattr(settings, 'CLICK_MERCHANT_ID', ''),
        'amount': f"{Decimal(amount_uzs):.2f}",
        'transaction_param': str(invoice.id),
    }
    if getattr(settings, 'CLICK_MERCHANT_USER_ID', ''):
        params['merchant_user_id'] = settings.CLICK_MERCHANT_USER_ID
    if return_url:
        params['return_url'] = return_url
    return f"https://my.click.uz/services/pay?{urllib.parse.urlencode(params)}"


def verify_payme_basic_auth(request) -> bool:
    """Payme Merchant API HTTP Basic Auth (`Paycom:<secret_key>`) tekshiruvi."""
    secret = getattr(settings, 'PAYME_SECRET_KEY', '')
    if not secret:
        return False
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    if not auth_header.startswith('Basic '):
        return False
    try:
        decoded = base64.b64decode(auth_header.split(' ', 1)[1]).decode('utf-8')
        login, key = decoded.split(':', 1)
        return login == 'Paycom' and key == secret
    except Exception:
        return False


def verify_click_signature(payload: dict, is_complete: bool = False) -> bool:
    """Click Shop API MD5 sign_string tekshiruvi."""
    secret = getattr(settings, 'CLICK_SECRET_KEY', '')
    if not secret:
        return False
    parts = [
        str(payload.get('click_trans_id', '')),
        str(payload.get('service_id', '')),
        secret,
        str(payload.get('merchant_trans_id', '')),
    ]
    if is_complete:
        parts.append(str(payload.get('merchant_prepare_id', '')))
    parts.extend([
        str(payload.get('amount', '')),
        str(payload.get('action', '')),
        str(payload.get('sign_time', '')),
    ])
    expected = hashlib.md5("".join(parts).encode('utf-8')).hexdigest()
    return expected.lower() == str(payload.get('sign_string', '')).lower()


def _finalize_gateway_payment(tx: PaymentGatewayTransaction) -> Payment:
    """Tasdiqlangan Payme/Click tranzaksiyasidan real `kindergarten.models.Payment` yaratadi."""
    if tx.payment_id:
        return tx.payment

    payment = Payment.objects.create(
        invoice=tx.invoice,
        amount=tx.amount,
        payment_method='CLICK_PAYME',
        duration_months=1,
        transaction_id=f"{tx.provider.upper()}-{tx.provider_tx_id}"[:100],
        notes=f"{tx.provider.title()} onlayn to'lov (avtomatik tasdiqlangan)",
        recorded_by=tx.user,
    )
    tx.payment = payment
    tx.status = 'PERFORMED'
    tx.performed_at = timezone.now()
    tx.save(update_fields=['payment', 'status', 'performed_at', 'updated_at'])

    if tx.user and tx.invoice:
        MobileNotification.objects.create(
            user=tx.user,
            child=tx.invoice.child,
            title=f"{tx.provider.title()} orqali to'lov qabul qilindi",
            subtitle=f"{tx.invoice.child.full_name} · {int(tx.amount):,} so'm".replace(',', ' '),
            description=f"Tranzaksiya: {payment.transaction_id}",
            notification_type='payment',
            action_label="Kvitansiyani ko'rish",
            is_unread=True,
        )
    return payment


def handle_payme_jsonrpc(request_data: dict) -> dict:
    """Payme JSON-RPC 2.0 Merchant API metodlarini qayta ishlaydi."""
    req_id = request_data.get('id')
    method = request_data.get('method')
    params = request_data.get('params') or {}

    def ok(result):
        return {'jsonrpc': '2.0', 'id': req_id, 'result': result}

    def err(code, msg):
        return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': code, 'message': {'uz': msg, 'ru': msg, 'en': msg}}}

    if method == 'CheckPerformTransaction':
        account = params.get('account') or {}
        inv_id = account.get('invoice_id')
        amount_tiyin = int(params.get('amount') or 0)
        inv = MonthlyInvoice.objects.filter(pk=inv_id).first()
        if not inv:
            return err(-31050, "Hisob-faktura (invoice) topilmadi.")
        if inv.status == 'PAID' or inv.remaining_debt <= 0:
            return err(-31051, "Ushbu invoys allaqachon to'langan.")
        if amount_tiyin <= 0:
            return err(-31001, "Noto'g'ri to'lov summasi.")
        return ok({'allow': True})

    if method == 'CreateTransaction':
        tx_id = str(params.get('id', ''))
        account = params.get('account') or {}
        inv_id = account.get('invoice_id')
        amount_tiyin = int(params.get('amount') or 0)
        inv = MonthlyInvoice.objects.filter(pk=inv_id).first()
        if not inv:
            return err(-31050, "Hisob-faktura topilmadi.")

        tx, created = PaymentGatewayTransaction.objects.get_or_create(
            provider='payme',
            provider_tx_id=tx_id,
            defaults={
                'invoice': inv,
                'amount': Decimal(amount_tiyin) / Decimal('100'),
                'status': 'CREATED',
                'raw_payload': request_data,
            },
        )
        create_ms = int(tx.created_at.timestamp() * 1000)
        return ok({'create_time': create_ms, 'transaction': str(tx.id), 'state': 1})

    if method == 'PerformTransaction':
        tx_id = str(params.get('id', ''))
        tx = PaymentGatewayTransaction.objects.filter(provider='payme', provider_tx_id=tx_id).select_related('invoice', 'invoice__child').first()
        if not tx:
            return err(-31003, "Tranzaksiya topilmadi.")
        if tx.status == 'CANCELLED':
            return err(-31008, "Tranzaksiya bekor qilingan.")
        _finalize_gateway_payment(tx)
        perform_ms = int((tx.performed_at or timezone.now()).timestamp() * 1000)
        return ok({'transaction': str(tx.id), 'perform_time': perform_ms, 'state': 2})

    if method == 'CancelTransaction':
        tx_id = str(params.get('id', ''))
        tx = PaymentGatewayTransaction.objects.filter(provider='payme', provider_tx_id=tx_id).first()
        if not tx:
            return err(-31003, "Tranzaksiya topilmadi.")
        tx.status = 'CANCELLED'
        tx.cancelled_at = timezone.now()
        tx.save(update_fields=['status', 'cancelled_at', 'updated_at'])
        cancel_ms = int(tx.cancelled_at.timestamp() * 1000)
        return ok({'transaction': str(tx.id), 'cancel_time': cancel_ms, 'state': -1})

    if method == 'CheckTransaction':
        tx_id = str(params.get('id', ''))
        tx = PaymentGatewayTransaction.objects.filter(provider='payme', provider_tx_id=tx_id).first()
        if not tx:
            return err(-31003, "Tranzaksiya topilmadi.")
        state_map = {'CREATED': 1, 'PERFORMED': 2, 'CANCELLED': -1}
        return ok({
            'create_time': int(tx.created_at.timestamp() * 1000),
            'perform_time': int(tx.performed_at.timestamp() * 1000) if tx.performed_at else 0,
            'cancel_time': int(tx.cancelled_at.timestamp() * 1000) if tx.cancelled_at else 0,
            'transaction': str(tx.id),
            'state': state_map.get(tx.status, 1),
            'reason': None,
        })

    return err(-32601, f"Metod qo'llab-quvvatlanmaydi: {method}")
