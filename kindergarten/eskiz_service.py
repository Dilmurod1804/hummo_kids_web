import logging
import re
from typing import Any, Dict, Optional

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


class EskizAPIError(Exception):
    """Eskiz.uz SMS API bilan bog'liq xatolik."""

    def __init__(self, message: str, status_code: Optional[int] = None, response_data: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.response_data = response_data


def normalize_uz_phone(raw_phone: Optional[str]) -> Optional[str]:
    """
    Telefon raqamni Eskiz.uz talab qiladigan `998XXXXXXXXX` (12 raqam) formatiga keltiradi.
    Qabul qilinadigan misollar:
        '+998 (90) 123-45-67' -> '998901234567'
        '998901234567'        -> '998901234567'
        '90 123 45 67'        -> '998901234567'
        '0901234567'          -> '998901234567'
        '8901234567'          -> None (noto'g'ri format)
    Noto'g'ri yoki bo'sh raqam bo'lsa `None` qaytaradi.
    """
    if not raw_phone:
        return None

    digits = re.sub(r'\D', '', str(raw_phone))
    if not digits:
        return None

    # 9 xonali mahalliy raqam (masalan: 901234567)
    if len(digits) == 9:
        digits = f"998{digits}"
    # 10 xonali 0 bilan boshlangan mahalliy raqam (masalan: 0901234567)
    elif len(digits) == 10 and digits.startswith('0'):
        digits = f"998{digits[1:]}"
    # 00998XXXXXXXXX kabi xalqaro prefiks
    elif len(digits) == 14 and digits.startswith('00998'):
        digits = digits[2:]

    if len(digits) == 12 and digits.startswith('998'):
        return digits

    return None


def _extract_eskiz_error(resp_data: Any, fallback: str) -> str:
    """Eskiz API javobidan tushunarli xatolik matnini ajratib oladi."""
    if isinstance(resp_data, dict):
        msg = resp_data.get('message')
        if isinstance(msg, dict):
            parts = []
            for key, val in msg.items():
                if isinstance(val, list):
                    parts.append(f"{key}: {', '.join(str(v) for v in val)}")
                else:
                    parts.append(f"{key}: {val}")
            if parts:
                return "; ".join(parts)
        elif msg:
            return str(msg)

        err = resp_data.get('error')
        if err:
            return str(err)
    return fallback


class EskizSMSService:
    """
    Eskiz.uz SMS API integratsiyasi:
    - Bearer tokenni olish va Django keshida saqlash
    - Token muddati tugaganda (401) avtomatik qayta login qilib yangilash
    - SMS yuborish (https://notify.eskiz.uz/api/message/sms/send)
    """

    TOKEN_CACHE_KEY = 'eskiz_sms_bearer_token'

    def __init__(
        self,
        email: Optional[str] = None,
        password: Optional[str] = None,
        sender_from: Optional[str] = None,
        base_url: Optional[str] = None,
        cache_timeout: Optional[int] = None,
        timeout: Optional[int] = None,
    ):
        self.email = (email if email is not None else getattr(settings, 'ESKIZ_EMAIL', '')).strip()
        self.password = (password if password is not None else getattr(settings, 'ESKIZ_PASSWORD', '')).strip()
        self.sender_from = (sender_from if sender_from is not None else getattr(settings, 'ESKIZ_FROM', '4546')).strip() or '4546'
        self.base_url = (base_url if base_url is not None else getattr(settings, 'ESKIZ_BASE_URL', 'https://notify.eskiz.uz/api')).rstrip('/')
        self.cache_timeout = cache_timeout if cache_timeout is not None else getattr(settings, 'ESKIZ_TOKEN_CACHE_TIMEOUT', 60 * 60 * 24 * 25)
        self.timeout = timeout if timeout is not None else getattr(settings, 'ESKIZ_TIMEOUT_SECONDS', 15)

    def is_configured(self) -> bool:
        """Eskiz hisob ma'lumotlari to'ldirilganligini tekshiradi."""
        return bool(self.email and self.password)

    def invalidate_token(self) -> None:
        """Keshdagi tokenni tozalaydi."""
        cache.delete(self.TOKEN_CACHE_KEY)

    def login(self) -> str:
        """
        Eskiz.uz ga login qilib yangi Bearer token oladi va keshga saqlaydi.
        """
        if not self.is_configured():
            raise EskizAPIError(
                "Eskiz.uz sozlamalari to'ldirilmagan. .env faylida ESKIZ_EMAIL va ESKIZ_PASSWORD qiymatlarini kiriting."
            )

        url = f"{self.base_url}/auth/login"
        try:
            response = requests.post(
                url,
                data={
                    'email': self.email,
                    'password': self.password,
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            logger.error("Eskiz login aloqa xatoligi: %s", exc)
            raise EskizAPIError(f"Eskiz serveriga ulanib bo'lmadi: {exc}") from exc

        try:
            resp_data = response.json()
        except ValueError:
            resp_data = {'raw': response.text}

        if response.status_code != 200:
            err_msg = _extract_eskiz_error(resp_data, f"Eskiz autentifikatsiya xatoligi (HTTP {response.status_code})")
            logger.error("Eskiz login xatoligi (%s): %s", response.status_code, err_msg)
            raise EskizAPIError(err_msg, status_code=response.status_code, response_data=resp_data)

        token = None
        if isinstance(resp_data, dict):
            data_block = resp_data.get('data')
            if isinstance(data_block, dict):
                token = data_block.get('token')
            if not token:
                token = resp_data.get('token')

        if not token:
            logger.error("Eskiz login javobida token topilmadi: %s", resp_data)
            raise EskizAPIError("Eskiz javobidan token olinmadi.", status_code=response.status_code, response_data=resp_data)

        cache.set(self.TOKEN_CACHE_KEY, token, timeout=self.cache_timeout)
        return token

    def get_token(self, force_refresh: bool = False) -> str:
        """
        Keshdan Bearer tokenni qaytaradi. Agar keshda yo'q bo'lsa yoki
        `force_refresh=True` bo'lsa, qayta login qilib yangi token oladi.
        """
        if not force_refresh:
            cached_token = cache.get(self.TOKEN_CACHE_KEY)
            if cached_token:
                return cached_token
        return self.login()

    def _post_sms(self, token: str, phone: str, message: str, callback_url: Optional[str] = None) -> requests.Response:
        url = f"{self.base_url}/message/sms/send"
        payload = {
            'mobile_phone': phone,
            'message': message,
            'from': self.sender_from,
        }
        if callback_url:
            payload['callback_url'] = callback_url

        return requests.post(
            url,
            headers={
                'Authorization': f'Bearer {token}',
            },
            data=payload,
            timeout=self.timeout,
        )

    def send_sms(self, phone: str, message: str, callback_url: Optional[str] = None) -> Dict[str, Any]:
        """
        Bitta telefon raqamga Eskiz.uz orqali SMS yuboradi.
        Token muddati tugagan bo'lsa (`401`), avtomatik qayta login qilib yana bir marta yuboradi.
        """
        normalized_phone = normalize_uz_phone(phone)
        if not normalized_phone:
            return {
                'success': False,
                'phone': str(phone or ''),
                'eskiz_id': '',
                'status': 'FAILED',
                'message': '',
                'error': f"Noto'g'ri telefon raqam formati: {phone or 'kiritilmagan'}",
                'http_status': 400,
                'raw_response': None,
            }

        clean_message = (message or '').strip()
        if not clean_message:
            return {
                'success': False,
                'phone': normalized_phone,
                'eskiz_id': '',
                'status': 'FAILED',
                'message': '',
                'error': "SMS matni bo'sh bo'lishi mumkin emas.",
                'http_status': 400,
                'raw_response': None,
            }

        try:
            token = self.get_token(force_refresh=False)
        except EskizAPIError as exc:
            return {
                'success': False,
                'phone': normalized_phone,
                'eskiz_id': '',
                'status': 'FAILED',
                'message': '',
                'error': str(exc),
                'http_status': exc.status_code or 500,
                'raw_response': exc.response_data,
            }

        try:
            response = self._post_sms(token, normalized_phone, clean_message, callback_url=callback_url)
            # Agar token muddati tugagan bo'lsa (401), keshni tozalab qayta login qilamiz va takrorlaymiz
            if response.status_code == 401:
                logger.warning("Eskiz token eskirgan (401). Qayta login qilinmoqda...")
                self.invalidate_token()
                try:
                    token = self.get_token(force_refresh=True)
                except EskizAPIError as exc:
                    return {
                        'success': False,
                        'phone': normalized_phone,
                        'eskiz_id': '',
                        'status': 'FAILED',
                        'message': '',
                        'error': f"Tokenni yangilashda xatolik: {exc}",
                        'http_status': exc.status_code or 401,
                        'raw_response': exc.response_data,
                    }
                response = self._post_sms(token, normalized_phone, clean_message, callback_url=callback_url)
        except requests.Timeout:
            logger.error("Eskiz SMS yuborishda timeout (%s)", normalized_phone)
            return {
                'success': False,
                'phone': normalized_phone,
                'eskiz_id': '',
                'status': 'FAILED',
                'message': '',
                'error': "Eskiz serveri javob berish vaqti tugadi (timeout).",
                'http_status': 504,
                'raw_response': None,
            }
        except requests.RequestException as exc:
            logger.error("Eskiz SMS aloqa xatoligi (%s): %s", normalized_phone, exc)
            return {
                'success': False,
                'phone': normalized_phone,
                'eskiz_id': '',
                'status': 'FAILED',
                'message': '',
                'error': f"Tarmoq xatoligi: {exc}",
                'http_status': 502,
                'raw_response': None,
            }

        try:
            resp_data = response.json()
        except ValueError:
            resp_data = {'raw': response.text}

        if response.status_code in (200, 201):
            eskiz_status = str(resp_data.get('status', '')).lower() if isinstance(resp_data, dict) else ''
            # Eskiz muvaffaqiyatli javobda odatda status: "waiting" yoki "success" qaytaradi
            if eskiz_status in ('error', 'failed'):
                err_msg = _extract_eskiz_error(resp_data, "Eskiz SMS yuborishni rad etdi.")
                return {
                    'success': False,
                    'phone': normalized_phone,
                    'eskiz_id': str(resp_data.get('id', '')) if isinstance(resp_data, dict) else '',
                    'status': 'FAILED',
                    'message': '',
                    'error': err_msg,
                    'http_status': response.status_code,
                    'raw_response': resp_data,
                }

            return {
                'success': True,
                'phone': normalized_phone,
                'eskiz_id': str(resp_data.get('id', '')) if isinstance(resp_data, dict) else '',
                'status': 'SENT',
                'message': str(resp_data.get('message', 'SMS yuborildi')) if isinstance(resp_data, dict) else 'SMS yuborildi',
                'error': '',
                'http_status': response.status_code,
                'raw_response': resp_data,
            }

        err_msg = _extract_eskiz_error(resp_data, f"Eskiz xatoligi (HTTP {response.status_code})")
        logger.warning("Eskiz SMS yuborilmadi (%s, HTTP %s): %s", normalized_phone, response.status_code, err_msg)
        return {
            'success': False,
            'phone': normalized_phone,
            'eskiz_id': str(resp_data.get('id', '')) if isinstance(resp_data, dict) else '',
            'status': 'FAILED',
            'message': '',
            'error': err_msg,
            'http_status': response.status_code,
            'raw_response': resp_data,
        }


def get_eskiz_service() -> EskizSMSService:
    """Standart sozlamalar bilan EskizSMSService obyektini qaytaradi."""
    return EskizSMSService()


def send_eskiz_sms(phone: str, message: str, callback_url: Optional[str] = None) -> Dict[str, Any]:
    """Qisqa yordamchi funksiya: bitta raqamga SMS yuborish."""
    return get_eskiz_service().send_sms(phone=phone, message=message, callback_url=callback_url)
