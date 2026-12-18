import logging
import os
from typing import Dict, Iterable, Optional

from django.conf import settings

logger = logging.getLogger(__name__)

_firebase_app = None
_firebase_init_attempted = False


def is_fcm_configured() -> bool:
    cred_path = getattr(settings, 'FIREBASE_CREDENTIALS_FILE', '') or ''
    return bool(cred_path and os.path.exists(cred_path))


def _get_firebase_messaging():
    """
    `firebase_admin` o'rnatilgan va `.env` da `FIREBASE_CREDENTIALS_FILE` ko'rsatilgan bo'lsa
    Firebase Messaging modulini qaytaradi; aks holda None (xavfsiz o'tkazib yuboriladi).
    """
    global _firebase_app, _firebase_init_attempted
    if not is_fcm_configured():
        return None
    try:
        import firebase_admin
        from firebase_admin import credentials, messaging

        if not _firebase_init_attempted:
            _firebase_init_attempted = True
            if not firebase_admin._apps:
                cred = credentials.Certificate(settings.FIREBASE_CREDENTIALS_FILE)
                _firebase_app = firebase_admin.initialize_app(cred)
            else:
                _firebase_app = firebase_admin.get_app()
        return messaging
    except ImportError:
        logger.info("firebase-admin paketi o'rnatilmagan. Push bildirishnomalar faqat in-app saqlanadi.")
        return None
    except Exception as exc:
        logger.error("Firebase FCM ishga tushirishda xatolik: %s", exc)
        return None


def send_push_to_token(
    token: str,
    title: str,
    body: str,
    data: Optional[Dict[str, str]] = None,
) -> Dict[str, object]:
    """Bitta qurilma push tokeniga FCM bildirishnoma yuboradi."""
    if not token:
        return {'sent': False, 'reason': 'no_token'}

    messaging = _get_firebase_messaging()
    if messaging is None:
        return {'sent': False, 'reason': 'fcm_not_configured'}

    try:
        str_data = {str(k): str(v) for k, v in (data or {}).items()}
        msg = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data=str_data,
            token=token,
        )
        msg_id = messaging.send(msg)
        return {'sent': True, 'message_id': msg_id}
    except Exception as exc:
        logger.warning("FCM push yuborishda xatolik (%s...): %s", token[:12], exc)
        return {'sent': False, 'reason': str(exc)}


def send_push_to_users(
    users: Iterable,
    title: str,
    body: str,
    data: Optional[Dict[str, str]] = None,
) -> Dict[str, int]:
    """
    Foydalanuvchilar ro'yxatiga `UserMobileProfile.push_token` orqali push yuboradi.
    """
    from .models import UserMobileProfile

    user_ids = [u.id if hasattr(u, 'id') else int(u) for u in users]
    tokens = list(
        UserMobileProfile.objects.filter(user_id__in=user_ids)
        .exclude(push_token__isnull=True)
        .exclude(push_token='')
        .values_list('push_token', flat=True)
        .distinct()
    )

    if not tokens:
        return {'total_tokens': 0, 'sent': 0, 'failed': 0}

    messaging = _get_firebase_messaging()
    if messaging is None:
        return {'total_tokens': len(tokens), 'sent': 0, 'failed': 0}

    sent = 0
    failed = 0
    for tok in tokens:
        res = send_push_to_token(tok, title=title, body=body, data=data)
        if res.get('sent'):
            sent += 1
        else:
            failed += 1
    return {'total_tokens': len(tokens), 'sent': sent, 'failed': failed}
