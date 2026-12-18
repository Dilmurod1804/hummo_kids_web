import random
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import authenticate
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from kindergarten.eskiz_service import EskizSMSService, normalize_uz_phone
from kindergarten.models import (
    ChatMessage,
    Child,
    ChildAttendance,
    Expense,
    Group,
    KindergartenSettings,
    MonthlyInvoice,
    Payment,
    SMSLog,
    User,
)
from .models import (
    ChildDailyReport,
    ChildMoment,
    DailyActivity,
    DailyFoodMenu,
    MobileNotification,
    ParentPaymentCard,
    PaymentGatewayTransaction,
    PhoneOTP,
    UserMobileProfile,
)
from .payment_gateways import (
    _finalize_gateway_payment,
    build_click_checkout_url,
    build_payme_checkout_url,
    handle_payme_jsonrpc,
    is_click_configured,
    is_payme_configured,
    verify_click_signature,
    verify_payme_basic_auth,
)
from .push_service import send_push_to_users
from .pagination import OptionalPageNumberPagination, StandardResultsSetPagination
from .permissions import (
    IsAdminOrManagerAPI,
    IsStaffOrReadOnlyAPI,
    get_accessible_children_queryset,
    get_accessible_groups_queryset,
    get_user_mobile_role,
    get_user_normalized_phone,
    is_admin_role,
    is_staff_role,
)
from .serializers import (
    AddCardRequestSerializer,
    CardSerializer,
    ChatMessageSerializer,
    ChatRoomSerializer,
    ChildAttendanceSerializer,
    ChildMomentSerializer,
    ChildSerializer,
    DailyActivitySerializer,
    DailyReportSerializer,
    ExpenseSerializer,
    FoodMenuItemSerializer,
    GroupSerializer,
    InvoiceSerializer,
    KindergartenInfoSerializer,
    LogoutRequestSerializer,
    MakePaymentRequestSerializer,
    MobileNotificationSerializer,
    PaymentCheckoutRequestSerializer,
    PaymentSerializer,
    PinRequestSerializer,
    ProfileUpdateSerializer,
    PushTokenRequestSerializer,
    RefreshTokenRequestSerializer,
    SMSLogSerializer,
    SendChatMessageRequestSerializer,
    SendOTPRequestSerializer,
    StaffLoginRequestSerializer,
    UZ_MONTHS,
    UserProfileSerializer,
    VerifyOTPRequestSerializer,
    _format_uzs,
)


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================

def _find_user_or_parent_children_by_phone(normalized_phone: str):
    """
    Telefon raqam bo'yicha mavjud `User` ni yoki `Child.parent_phone` bilan mos bolalarni topadi.
    """
    matched_user = None
    for u in User.objects.filter(is_active=True).only('id', 'username', 'phone_number', 'role', 'first_name', 'last_name'):
        if normalize_uz_phone(u.phone_number) == normalized_phone:
            matched_user = u
            break

    matched_children = [
        c for c in Child.objects.filter(is_archived=False, is_active=True).only('id', 'parent_phone', 'parent_full_name')
        if normalize_uz_phone(c.parent_phone) == normalized_phone
    ]
    return matched_user, matched_children


def _get_or_create_mobile_user(normalized_phone: str):
    """
    OTP tasdiqlangach foydalanuvchini topadi yoki (ota-ona bolasi bazada mavjud bo'lsa)
    xavfsiz tarzda ota-ona `User` + `UserMobileProfile` yozuvini yaratadi.
    """
    user, children = _find_user_or_parent_children_by_phone(normalized_phone)
    if user:
        default_role = get_user_mobile_role(user)
        profile, _ = UserMobileProfile.objects.get_or_create(
            user=user,
            defaults={'mobile_role': default_role},
        )
        return user, profile

    if not children:
        return None, None

    first_child = children[0]
    parent_full = (first_child.parent_full_name or "Ota-ona").strip()
    parts = parent_full.split(' ', 1)
    first_name = parts[0][:60]
    last_name = parts[1][:60] if len(parts) > 1 else ''

    base_username = f"parent_{normalized_phone}"
    username = base_username
    counter = 1
    while User.objects.filter(username=username).exists():
        username = f"{base_username}_{counter}"
        counter += 1

    user = User.objects.create(
        username=username,
        first_name=first_name,
        last_name=last_name,
        phone_number=f"+{normalized_phone}",
        role='OTHER',
        is_staff=False,
        is_superuser=False,
        is_active=True,
    )
    user.set_unusable_password()
    user.save(update_fields=['password'])

    profile, _ = UserMobileProfile.objects.get_or_create(
        user=user,
        defaults={'mobile_role': 'parent'},
    )
    return user, profile


def _ensure_mobile_profile(user):
    profile, _ = UserMobileProfile.objects.get_or_create(
        user=user,
        defaults={'mobile_role': get_user_mobile_role(user)},
    )
    return profile


def _get_child_for_user_or_404(user, child_id):
    return get_object_or_404(get_accessible_children_queryset(user), pk=child_id)


def _detect_card_type(digits: str) -> str:
    if digits.startswith('9860'):
        return 'humo'
    if digits.startswith('8600') or digits.startswith('5614'):
        return 'uzcard'
    if digits.startswith('4'):
        return 'visa'
    if digits.startswith(('51', '52', '53', '54', '55')) or digits.startswith('22'):
        return 'mastercard'
    return 'humo'


def _mask_card_number(digits: str) -> str:
    return f"{digits[:4]} **** **** {digits[-4:]}"


def _parse_date_param(raw_date):
    if not raw_date:
        return timezone.localdate()
    try:
        return datetime.strptime(str(raw_date).strip(), '%Y-%m-%d').date()
    except ValueError:
        return timezone.localdate()


def _get_accessible_chat_rooms(user):
    """
    Foydalanuvchiga ruxsat etilgan chat xonalarini (`room_name` -> metadata) qaytaradi.
    Mavjud `kindergarten.models.ChatMessage` jadvali bilan to'g'ridan-to'g'ri ishlaydi.
    """
    rooms = {}
    role = get_user_mobile_role(user)

    if role in ('admin', 'teacher'):
        rooms['general'] = {
            'id': 'general',
            'name': "Umumiy Xodimlar Chati",
            'role': "Humo Kids jamoasi",
            'initials': 'HK',
            'recipient_id': None,
        }
        rooms['teachers'] = {
            'id': 'teachers',
            'name': "Tarbiyachilar Xonasi",
            'role': "Tarbiyachilar muloqoti",
            'initials': 'TX',
            'recipient_id': None,
        }
        if role == 'admin':
            rooms['management'] = {
                'id': 'management',
                'name': "Rahbariyat Muhokamasi",
                'role': "Direktor va Menejerlar",
                'initials': 'RM',
                'recipient_id': None,
            }
        for grp in get_accessible_groups_queryset(user):
            rid = f"group_{grp.id}"
            rooms[rid] = {
                'id': rid,
                'name': f"Guruh: {grp.name}",
                'role': f"{grp.children_count} nafar bola",
                'initials': (grp.name[:2] or 'GR').upper(),
                'recipient_id': None,
            }
        # Ota-onalar bilan bevosita 1-ga-1 chatlar
        if role == 'admin':
            # Direktor/Menejer barcha mobil ota-onalar bilan alohida maxfiy `director_parent_<parent_id>` xonasida yozishadi
            for prof in UserMobileProfile.objects.filter(mobile_role='parent', user__is_active=True).select_related('user'):
                p_user = prof.user
                if p_user.id == user.id:
                    continue
                rid = f"director_parent_{p_user.id}"
                p_name = p_user.get_full_name() or p_user.username
                parts = p_name.split()
                initials = ((parts[0][:1] if parts else '') + (parts[1][:1] if len(parts) > 1 else '')).upper() or 'OT'
                rooms[rid] = {
                    'id': rid,
                    'name': p_name,
                    'role': f"Ota-ona · {p_user.phone_number or ''}".strip(' ·'),
                    'initials': initials,
                    'recipient_id': p_user.id,
                }

        direct_msgs = ChatMessage.objects.filter(
            Q(room_name__startswith='direct_') & (Q(sender=user) | Q(recipient=user))
        ).select_related('sender', 'recipient').order_by('-created_at')
        for m in direct_msgs:
            if m.room_name in rooms:
                continue
            other = m.recipient if m.sender_id == user.id else m.sender
            if other:
                other_name = other.get_full_name() or other.username
                parts = other_name.split()
                initials = ((parts[0][:1] if parts else '') + (parts[1][:1] if len(parts) > 1 else '')).upper() or 'OT'
                rooms[m.room_name] = {
                    'id': m.room_name,
                    'name': other_name,
                    'role': other.get_role_display(),
                    'initials': initials,
                    'recipient_id': other.id,
                }
        return rooms

    # Parent: 1) Direktor bilan alohida maxfiy shaxsiy chat (`director_parent_<parent_id>`)
    director_user = (
        User.objects.filter(role='DIRECTOR', is_active=True).order_by('id').first()
        or User.objects.filter(is_superuser=True, is_active=True).order_by('id').first()
    )
    if director_user and director_user.id != user.id:
        d_rid = f"director_parent_{user.id}"
        d_name = director_user.get_full_name() or "Bog'cha Direktori"
        parts = d_name.split()
        initials = ((parts[0][:1] if parts else '') + (parts[1][:1] if len(parts) > 1 else '')).upper() or 'DR'
        rooms[d_rid] = {
            'id': d_rid,
            'name': d_name,
            'role': "Bog'cha direktori (Shaxsiy chat)",
            'initials': initials,
            'recipient_id': director_user.id,
        }

    children = list(get_accessible_children_queryset(user))
    for child in children:
        if child.group:
            grp = child.group
            # Guruh tarbiyachisi bilan shaxsiy chat
            if grp.primary_teacher:
                t = grp.primary_teacher
                t_name = t.get_full_name() or t.username
                lo, hi = sorted([user.id, t.id])
                rid = f"direct_{lo}_{hi}"
                parts = t_name.split()
                initials = ((parts[0][:1] if parts else '') + (parts[1][:1] if len(parts) > 1 else '')).upper() or 'TR'
                rooms[rid] = {
                    'id': rid,
                    'name': t_name,
                    'role': f"{child.first_name} · {grp.name} tarbiyachisi",
                    'initials': initials,
                    'recipient_id': t.id,
                }
            # Guruh e'lonlar xonasi
            g_rid = f"group_{grp.id}"
            rooms[g_rid] = {
                'id': g_rid,
                'name': f"{grp.name} e'lonlari",
                'role': f"{child.first_name} guruhi",
                'initials': (grp.name[:2] or 'GR').upper(),
                'recipient_id': None,
            }

    # Bog'cha menejeri bilan alohida shaxsiy chat (agar alohida menejer bo'lsa)
    manager_user = User.objects.filter(role='MANAGER', is_active=True).first()
    if manager_user and manager_user.id != user.id:
        lo, hi = sorted([user.id, manager_user.id])
        m_rid = f"direct_{lo}_{hi}"
        if m_rid not in rooms:
            m_name = manager_user.get_full_name() or "Bog'cha Menejeri"
            parts = m_name.split()
            initials = ((parts[0][:1] if parts else '') + (parts[1][:1] if len(parts) > 1 else '')).upper() or 'MN'
            rooms[m_rid] = {
                'id': m_rid,
                'name': m_name,
                'role': "Bog'cha menejeri",
                'initials': initials,
                'recipient_id': manager_user.id,
            }

    # Umumiy bog'cha e'lonlari
    rooms['announcements'] = {
        'id': 'announcements',
        'name': "Bog'cha e'lonlari",
        'role': "Barcha ota-onalar uchun",
        'initials': 'HK',
        'recipient_id': None,
    }
    return rooms


# ==============================================================================
# 1. AUTH & SECURITY ENDPOINTS
# ==============================================================================

class SendOTPView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        tags=['Auth & Security'],
        summary="Telefon raqamiga SMS OTP kod yuborish (Eskiz.uz)",
        request=SendOTPRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = SendOTPRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        phone = serializer.validated_data['phone']

        # Foydalanuvchi yoki ota-ona bolasi bazada mavjudligini tekshirish
        user, children = _find_user_or_parent_children_by_phone(phone)
        if not user and not children:
            return Response(
                {
                    'success': False,
                    'detail': "Bu telefon raqami Humo Kids tizimida ro'yxatdan o'tmagan. Bog'cha ma'muriyatiga murojaat qiling.",
                    'message': "Bu telefon raqami Humo Kids tizimida ro'yxatdan o'tmagan.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        # Qayta yuborish cheklovi (cooldown)
        cooldown_sec = getattr(settings, 'MOBILE_OTP_COOLDOWN_SECONDS', 45)
        recent_otp = PhoneOTP.objects.filter(
            phone=phone,
            created_at__gte=timezone.now() - timedelta(seconds=cooldown_sec),
        ).first()
        if recent_otp:
            wait_sec = max(1, int(cooldown_sec - (timezone.now() - recent_otp.created_at).total_seconds()))
            return Response(
                {
                    'success': False,
                    'detail': f"SMS kod yaqinda yuborilgan. Iltimos, {wait_sec} soniyadan keyin qayta urinib ko'ring.",
                    'message': f"{wait_sec} soniyadan keyin qayta urinib ko'ring.",
                    'retry_after': wait_sec,
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        # Eski ishlatilmagan kodlarni bekor qilish
        PhoneOTP.objects.filter(phone=phone, is_used=False).update(is_used=True)

        otp_length = getattr(settings, 'MOBILE_OTP_LENGTH', 4)
        low = 10 ** (otp_length - 1)
        high = (10 ** otp_length) - 1
        raw_code = str(random.randint(low, high))

        ttl_sec = getattr(settings, 'MOBILE_OTP_TTL_SECONDS', 300)
        otp_obj = PhoneOTP(
            phone=phone,
            expires_at=timezone.now() + timedelta(seconds=ttl_sec),
        )
        otp_obj.set_code(raw_code)
        otp_obj.save()

        otp_template = getattr(
            settings,
            'ESKIZ_OTP_TEMPLATE',
            "Humo Kids ilovasiga kirish uchun tasdiqlash kodi: {code}. Kodni hech kimga bermang!",
        )
        sms_text = otp_template.replace('{code}', raw_code)
        eskiz = EskizSMSService()
        sms_sent = False
        sms_error = ''

        if eskiz.is_configured():
            send_res = eskiz.send_sms(phone=phone, message=sms_text)
            sms_sent = bool(send_res.get('success'))
            sms_error = send_res.get('error') or ''

            SMSLog.objects.create(
                phone=phone,
                parent_name=(user.get_full_name() if user else (children[0].parent_full_name if children else '')),
                child_names=", ".join(c.full_name for c in children)[:300] if children else '',
                message="Humo Kids OTP tasdiqlash kodi yuborildi (kod yashirilgan)",
                status='SENT' if sms_sent else 'FAILED',
                provider_message_id=send_res.get('eskiz_id') or '',
                error_message=sms_error,
                response_data=send_res.get('raw_response'),
                sent_by=user if user else None,
            )

            if not sms_sent and not settings.DEBUG:
                return Response(
                    {
                        'success': False,
                        'detail': f"SMS yuborishda xatolik yuz berdi: {sms_error}",
                        'message': "SMS yuborilmadi, keyinroq urinib ko'ring.",
                    },
                    status=status.HTTP_502_BAD_GATEWAY,
                )
        elif not settings.DEBUG:
            return Response(
                {
                    'success': False,
                    'detail': "Eskiz.uz SMS servisi sozlanmagan.",
                    'message': "SMS xizmati vaqtincha ishlamayapti.",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        payload = {
            'success': True,
            'message': "Tasdiqlash kodi SMS orqali yuborildi.",
            'phone': f"+{phone}",
            'expires_in': ttl_sec,
            'retry_after': cooldown_sec,
        }
        if settings.DEBUG and not sms_sent:
            payload['debug_code'] = raw_code
            payload['debug_note'] = "DEBUG rejimda Eskiz sozlanmagani uchun sinov kodi qaytarildi."
        return Response(payload, status=status.HTTP_200_OK)


class VerifyOTPView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        tags=['Auth & Security'],
        summary="SMS OTP kodini tasdiqlash va JWT token (access/refresh) olish",
        request=VerifyOTPRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = VerifyOTPRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        phone = serializer.validated_data['phone']
        code = serializer.validated_data['code']

        otp_obj = PhoneOTP.objects.filter(phone=phone, is_used=False).order_by('-created_at').first()
        if not otp_obj:
            return Response(
                {'success': False, 'detail': "Faol tasdiqlash kodi topilmadi. Yangi kod so'rang."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if otp_obj.is_expired:
            otp_obj.is_used = True
            otp_obj.save(update_fields=['is_used'])
            return Response(
                {'success': False, 'detail': "Tasdiqlash kodi muddati tugagan. Yangi kod so'rang."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        max_attempts = getattr(settings, 'MOBILE_OTP_MAX_ATTEMPTS', 5)
        if otp_obj.attempts >= max_attempts:
            otp_obj.is_used = True
            otp_obj.save(update_fields=['is_used'])
            return Response(
                {'success': False, 'detail': "Juda ko'p noto'g'ri urinish. Yangi kod so'rang."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        if not otp_obj.verify_code(code):
            otp_obj.attempts += 1
            otp_obj.save(update_fields=['attempts'])
            remaining = max(0, max_attempts - otp_obj.attempts)
            return Response(
                {
                    'success': False,
                    'detail': f"Tasdiqlash kodi noto'g'ri. Qolgan urinishlar: {remaining}",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        user, _profile = _get_or_create_mobile_user(phone)
        if not user:
            return Response(
                {'success': False, 'detail': "Foydalanuvchi tizimda topilmadi."},
                status=status.HTTP_404_NOT_FOUND,
            )

        otp_obj.is_used = True
        otp_obj.save(update_fields=['is_used'])

        refresh = RefreshToken.for_user(user)
        access_token = str(refresh.access_token)
        refresh_token = str(refresh)

        user_data = UserProfileSerializer(user, context={'request': request}).data
        return Response(
            {
                'success': True,
                'access_token': access_token,
                'refresh_token': refresh_token,
                'access': access_token,
                'refresh': refresh_token,
                'token_type': 'bearer',
                'user': user_data,
            },
            status=status.HTTP_200_OK,
        )


class StaffLoginView(APIView):
    """
    Direktor, Menejer va Tarbiyachilar uchun saytdagi o'z login (yoki telefon) va parollari
    orqali mobil ilovaga kirish (JWT access/refresh token beradi).
    """
    permission_classes = [AllowAny]

    @extend_schema(
        tags=['Auth & Security'],
        summary="Direktor va Tarbiyachilar uchun login + parol orqali kirish",
        request=StaffLoginRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = StaffLoginRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = serializer.validated_data['username'].strip()
        password = serializer.validated_data['password']

        user = authenticate(request, username=username, password=password)
        if not user:
            return Response(
                {
                    'success': False,
                    'detail': "Login yoki parol noto'g'ri. Iltimos, qayta tekshiring.",
                    'message': "Login yoki parol noto'g'ri.",
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not user.is_active:
            return Response(
                {
                    'success': False,
                    'detail': "Ushbu xodim hisobi nofaol holatda.",
                    'message': "Hisob nofaol.",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        mobile_role = get_user_mobile_role(user)
        profile, _ = UserMobileProfile.objects.get_or_create(
            user=user,
            defaults={'mobile_role': mobile_role},
        )
        if profile.mobile_role != mobile_role and mobile_role in ('admin', 'teacher'):
            profile.mobile_role = mobile_role
            profile.save(update_fields=['mobile_role', 'updated_at'])

        refresh = RefreshToken.for_user(user)
        access_token = str(refresh.access_token)
        refresh_token = str(refresh)

        user_data = UserProfileSerializer(user, context={'request': request}).data
        return Response(
            {
                'success': True,
                'access_token': access_token,
                'refresh_token': refresh_token,
                'access': access_token,
                'refresh': refresh_token,
                'token_type': 'bearer',
                'user': user_data,
            },
            status=status.HTTP_200_OK,
        )


class RefreshTokenAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        tags=['Auth & Security'],
        summary="JWT Access tokenni Refresh token yordamida yangilash",
        request=RefreshTokenRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = RefreshTokenRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_refresh = serializer.validated_data['token']

        try:
            old_refresh = RefreshToken(raw_refresh)
            user_id = old_refresh.get('user_id')
            user = User.objects.filter(id=user_id, is_active=True).first()
            if not user:
                return Response({'success': False, 'detail': "Foydalanuvchi topilmadi yoki nofaol."}, status=status.HTTP_401_UNAUTHORIZED)

            # Eski refresh tokenni qora ro'yxatga qo'shish va yangisini berish
            try:
                old_refresh.blacklist()
            except Exception:
                pass

            new_refresh = RefreshToken.for_user(user)
            access_str = str(new_refresh.access_token)
            refresh_str = str(new_refresh)
            return Response(
                {
                    'success': True,
                    'access_token': access_str,
                    'refresh_token': refresh_str,
                    'access': access_str,
                    'refresh': refresh_str,
                    'token_type': 'bearer',
                },
                status=status.HTTP_200_OK,
            )
        except TokenError:
            return Response(
                {'success': False, 'detail': "Refresh token yaroqsiz yoki muddati tugagan."},
                status=status.HTTP_401_UNAUTHORIZED,
            )


class LogoutAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Auth & Security'],
        summary="Ilovadan chiqish (Refresh tokenni bekor qilish va push tokenni tozalash)",
        request=LogoutRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = LogoutRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_refresh = serializer.validated_data.get('refresh') or serializer.validated_data.get('refresh_token')

        if raw_refresh:
            try:
                RefreshToken(raw_refresh).blacklist()
            except Exception:
                pass

        profile = _ensure_mobile_profile(request.user)
        if profile.push_token:
            profile.push_token = None
            profile.save(update_fields=['push_token', 'updated_at'])

        return Response({'success': True, 'message': "Tizimdan muvaffaqiyatli chiqildi."}, status=status.HTTP_200_OK)


class CurrentUserProfileView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Auth & Security'],
        summary="Joriy foydalanuvchi profilini olish",
        responses={200: UserProfileSerializer},
    )
    def get(self, request):
        _ensure_mobile_profile(request.user)
        return Response(UserProfileSerializer(request.user, context={'request': request}).data)

    @extend_schema(
        tags=['Auth & Security'],
        summary="Joriy foydalanuvchi profilini qisman yangilash",
        request=ProfileUpdateSerializer,
        responses={200: UserProfileSerializer},
    )
    def patch(self, request):
        return _update_user_profile(request)

    @extend_schema(
        tags=['Auth & Security'],
        summary="Joriy foydalanuvchi profilini yangilash",
        request=ProfileUpdateSerializer,
        responses={200: UserProfileSerializer},
    )
    def put(self, request):
        return _update_user_profile(request)


def _update_user_profile(request):
    serializer = ProfileUpdateSerializer(data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    user = request.user
    profile = _ensure_mobile_profile(user)

    user_fields = []
    if 'name' in data and data['name'].strip():
        parts = data['name'].strip().split(' ', 1)
        user.first_name = parts[0][:60]
        user.last_name = parts[1][:60] if len(parts) > 1 else ''
        user_fields.extend(['first_name', 'last_name'])
    else:
        if 'first_name' in data:
            user.first_name = data['first_name'].strip()[:60]
            user_fields.append('first_name')
        if 'last_name' in data:
            user.last_name = data['last_name'].strip()[:60]
            user_fields.append('last_name')

    if 'email' in data:
        user.email = data['email'] or ''
        user_fields.append('email')

    if 'avatar' in request.FILES:
        user.avatar = request.FILES['avatar']
        user_fields.append('avatar')

    if user_fields:
        user.save(update_fields=list(set(user_fields)))

    profile_fields = []
    if 'biometric_enabled' in data:
        profile.biometric_enabled = data['biometric_enabled']
        profile_fields.append('biometric_enabled')
    if 'language' in data:
        profile.language = data['language']
        profile_fields.append('language')
    if 'push_token' in data:
        profile.push_token = data['push_token']
        profile_fields.append('push_token')
    if 'device_platform' in data:
        profile.device_platform = data['device_platform']
        profile_fields.append('device_platform')

    if profile_fields:
        profile.save(update_fields=profile_fields + ['updated_at'])
        user.mobile_profile = profile

    return Response(UserProfileSerializer(user, context={'request': request}).data)


class SetPinView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Auth & Security'],
        summary="4 xonali xavfsizlik PIN-kodini o'rnatish",
        request=PinRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = PinRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile = _ensure_mobile_profile(request.user)
        profile.set_pin(serializer.validated_data['pin'])
        profile.save(update_fields=['pin_hash', 'pin_failed_attempts', 'pin_locked_until', 'updated_at'])

        return Response(
            {
                'success': True,
                'has_pin': True,
                'message': "PIN-kod muvaffaqiyatli o'rnatildi.",
            },
            status=status.HTTP_200_OK,
        )


class VerifyPinView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Auth & Security'],
        summary="PIN-kodni tekshirish (ilova qulfini ochish)",
        request=PinRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = PinRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        profile = _ensure_mobile_profile(request.user)
        if not profile.has_pin:
            return Response(
                {'success': False, 'valid': False, 'detail': "PIN-kod hali o'rnatilmagan."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if profile.is_pin_locked:
            remain_sec = max(1, int((profile.pin_locked_until - timezone.now()).total_seconds()))
            return Response(
                {
                    'success': False,
                    'valid': False,
                    'detail': f"Ko'p noto'g'ri urinish sababli {remain_sec} soniyaga bloklandi.",
                    'retry_after': remain_sec,
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        is_valid = profile.verify_pin(serializer.validated_data['pin'])
        if not is_valid:
            return Response(
                {
                    'success': False,
                    'valid': False,
                    'detail': "PIN-kod noto'g'ri.",
                    'remaining_attempts': max(0, 5 - profile.pin_failed_attempts),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                'success': True,
                'valid': True,
                'message': "PIN-kod tasdiqlandi.",
            },
            status=status.HTTP_200_OK,
        )


class RegisterPushTokenView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Auth & Security'],
        summary="FCM / APNs Push bildirishnoma tokenini saqlash",
        request=PushTokenRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = PushTokenRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile = _ensure_mobile_profile(request.user)
        profile.push_token = serializer.validated_data['push_token']
        profile.device_platform = serializer.validated_data.get('device_platform', 'android')
        profile.save(update_fields=['push_token', 'device_platform', 'updated_at'])
        return Response({'success': True, 'message': "Push token saqlandi."})


# ==============================================================================
# 2. HOME DASHBOARD ENDPOINT
# ==============================================================================

class HomeDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Home'],
        summary="Bosh sahifa (Home) jamlangan ma'lumotlari",
        responses={200: dict},
    )
    def get(self, request):
        today = timezone.localdate()
        kg_settings = KindergartenSettings.get_settings()
        children_qs = get_accessible_children_queryset(request.user)
        children = list(children_qs)
        child_ids = [c.id for c in children]

        att_map = {
            a.child_id: a
            for a in ChildAttendance.objects.filter(child_id__in=child_ids, date=today)
        }
        children_data = ChildSerializer(
            children,
            many=True,
            context={'request': request, 'today_attendance_map': att_map, 'kg_settings': kg_settings},
        ).data

        # Moliya qisqacha ma'lumoti
        invoices_qs = MonthlyInvoice.objects.filter(
            child_id__in=child_ids,
            month=today.month,
            year=today.year,
        ).select_related('child')

        unpaid_count = 0
        total_debt = Decimal('0.00')
        total_paid = Decimal('0.00')
        for inv in invoices_qs:
            total_paid += inv.paid_amount
            if inv.status != 'PAID' and inv.remaining_debt > 0 and not inv.child.is_exempt_from_billing(today.month, today.year):
                unpaid_count += 1
                total_debt += inv.remaining_debt

        unread_notifications = MobileNotification.objects.filter(user=request.user, is_unread=True).count()
        rooms = _get_accessible_chat_rooms(request.user)
        unread_messages = ChatMessage.objects.filter(
            room_name__in=list(rooms.keys()),
            is_read=False,
        ).exclude(sender=request.user).count()

        return Response({
            'date': today.strftime('%Y-%m-%d'),
            'month': today.month,
            'year': today.year,
            'month_label': f"{UZ_MONTHS.get(today.month)} {today.year}",
            'user': UserProfileSerializer(request.user, context={'request': request}).data,
            'kindergarten': KindergartenInfoSerializer(kg_settings).data,
            'children': children_data,
            'unread_notifications_count': unread_notifications,
            'unread_messages_count': unread_messages,
            'finance_summary': {
                'unpaid_invoices_count': unpaid_count,
                'total_remaining_debt': float(total_debt),
                'total_remaining_debt_formatted': _format_uzs(total_debt),
                'total_paid_this_month': float(total_paid),
            },
        })


# ==============================================================================
# 3. CHILDREN, GROUPS, ATTENDANCE, DAILY REPORT, MENU, ACTIVITIES, MOMENTS
# ==============================================================================

class ChildrenListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ChildSerializer
    pagination_class = OptionalPageNumberPagination
    search_fields = ['first_name', 'last_name', 'parent_full_name', 'parent_phone']

    @extend_schema(
        tags=['Children & Reports'],
        summary="Foydalanuvchiga tegishli bolalar ro'yxati",
        parameters=[
            OpenApiParameter('group_id', int, description="Guruh ID bo'yicha filter"),
            OpenApiParameter('search', str, description="Ism yoki telefon bo'yicha qidirish"),
            OpenApiParameter('page', int, description="Sahifalash (ixtiyoriy)"),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        qs = get_accessible_children_queryset(self.request.user).order_by('first_name', 'last_name')
        group_id = self.request.query_params.get('group_id')
        if group_id and str(group_id).isdigit():
            qs = qs.filter(group_id=int(group_id))
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        today = timezone.localdate()
        children_ids = list(self.get_queryset().values_list('id', flat=True))
        ctx['today_attendance_map'] = {
            a.child_id: a
            for a in ChildAttendance.objects.filter(child_id__in=children_ids, date=today)
        }
        ctx['kg_settings'] = KindergartenSettings.get_settings()
        return ctx


class ChildDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Children & Reports'],
        summary="Bola haqida to'liq ma'lumot",
        responses={200: ChildSerializer},
    )
    def get(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        kg = KindergartenSettings.get_settings()
        return Response(ChildSerializer(child, context={'request': request, 'kg_settings': kg}).data)


class ChildDailyReportView(APIView):
    permission_classes = [IsStaffOrReadOnlyAPI]

    @extend_schema(
        tags=['Children & Reports'],
        summary="Farzandning kunlik hisoboti (kayfiyat, uyqu, ovqatlanish, mashg'ulot)",
        parameters=[OpenApiParameter('date', str, description="YYYY-MM-DD (standart: bugun)")],
        responses={200: DailyReportSerializer},
    )
    def get(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        target_date = _parse_date_param(request.query_params.get('date'))

        report = ChildDailyReport.objects.filter(child=child, date=target_date).first()
        if report:
            return Response(DailyReportSerializer(report).data)

        # Agar tarbiyachi hali qo'lda yozmagan bo'lsa, haqiqiy davomat asosida standart hisobot qaytaramiz
        att = ChildAttendance.objects.filter(child=child, date=target_date).first()
        if att and att.status != 'PRESENT':
            return Response({
                'child_id': str(child.id),
                'date': target_date.strftime('%Y-%m-%d'),
                'mood': att.get_status_display(),
                'sleep_duration': '—',
                'meals_score': '0%',
                'activities_completed': '0 ta',
                'teacher_comment': att.notes or "Bola ushbu kunda bog'chaga kelmagan.",
            })

        return Response({
            'child_id': str(child.id),
            'date': target_date.strftime('%Y-%m-%d'),
            'mood': "A'lo",
            'sleep_duration': "2 soat",
            'meals_score': "100%",
            'activities_completed': "4 ta",
            'teacher_comment': att.notes if att and att.notes else "Bola kunni faol va quvnoq o'tkazmoqda.",
        })

    @extend_schema(
        tags=['Children & Reports'],
        summary="Farzandning kunlik hisobotini kiritish / yangilash (Tarbiyachi/Direktor)",
        request=DailyReportSerializer,
        responses={200: DailyReportSerializer},
    )
    def post(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        target_date = _parse_date_param(request.data.get('date'))

        report, _ = ChildDailyReport.objects.update_or_create(
            child=child,
            date=target_date,
            defaults={
                'mood': request.data.get('mood', "A'lo"),
                'sleep_duration': request.data.get('sleep_duration', '2 soat'),
                'meals_score': request.data.get('meals_score', '100%'),
                'activities_completed': request.data.get('activities_completed', '4 ta'),
                'teacher_comment': request.data.get('teacher_comment', ''),
                'created_by': request.user,
            },
        )
        return Response(DailyReportSerializer(report).data, status=status.HTTP_200_OK)


class ChildFoodMenuView(APIView):
    permission_classes = [IsStaffOrReadOnlyAPI]

    @extend_schema(
        tags=['Children & Reports'],
        summary="Farzand uchun kunlik taomnoma (ovqatlanish menyusi)",
        parameters=[OpenApiParameter('date', str, description="YYYY-MM-DD")],
        responses={200: FoodMenuItemSerializer(many=True)},
    )
    def get(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        target_date = _parse_date_param(request.query_params.get('date'))

        qs = DailyFoodMenu.objects.filter(date=target_date).filter(
            Q(group__isnull=True) | Q(group=child.group)
        )
        if qs.exists():
            return Response(FoodMenuItemSerializer(qs, many=True).data)

        # Agar ushbu kun uchun maxsus menyu kiritilmagan bo'lsa, eng so'nggi kungi menyuni tekshiramiz
        latest_date = DailyFoodMenu.objects.filter(
            Q(group__isnull=True) | Q(group=child.group)
        ).order_by('-date').values_list('date', flat=True).first()
        if latest_date:
            qs = DailyFoodMenu.objects.filter(date=latest_date).filter(
                Q(group__isnull=True) | Q(group=child.group)
            )
            return Response(FoodMenuItemSerializer(qs, many=True).data)

        return Response([])

    @extend_schema(
        tags=['Children & Reports'],
        summary="Kunlik taomnoma bandini qo'shish (Tarbiyachi/Direktor)",
        request=FoodMenuItemSerializer,
        responses={201: FoodMenuItemSerializer},
    )
    def post(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        data = request.data.copy()
        if not data.get('group') and child.group_id:
            data['group'] = child.group_id
        serializer = FoodMenuItemSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        item = serializer.save()
        return Response(FoodMenuItemSerializer(item).data, status=status.HTTP_201_CREATED)


class ChildActivitiesView(APIView):
    permission_classes = [IsStaffOrReadOnlyAPI]

    @extend_schema(
        tags=['Children & Reports'],
        summary="Farzandning kunlik mashg'ulotlar jadvali",
        parameters=[OpenApiParameter('date', str, description="YYYY-MM-DD")],
        responses={200: DailyActivitySerializer(many=True)},
    )
    def get(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        target_date = _parse_date_param(request.query_params.get('date'))

        qs = DailyActivity.objects.filter(date=target_date).filter(
            Q(group__isnull=True) | Q(group=child.group)
        )
        if not qs.exists():
            latest_date = DailyActivity.objects.filter(
                Q(group__isnull=True) | Q(group=child.group)
            ).order_by('-date').values_list('date', flat=True).first()
            if latest_date:
                qs = DailyActivity.objects.filter(date=latest_date).filter(
                    Q(group__isnull=True) | Q(group=child.group)
                )
        return Response(DailyActivitySerializer(qs, many=True).data)

    @extend_schema(
        tags=['Children & Reports'],
        summary="Kunlik mashg'ulot qo'shish (Tarbiyachi/Direktor)",
        request=DailyActivitySerializer,
        responses={201: DailyActivitySerializer},
    )
    def post(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        data = request.data.copy()
        if not data.get('group') and child.group_id:
            data['group'] = child.group_id
        serializer = DailyActivitySerializer(data=data)
        serializer.is_valid(raise_exception=True)
        act = serializer.save()
        return Response(DailyActivitySerializer(act).data, status=status.HTTP_201_CREATED)


class ChildMomentsView(APIView):
    permission_classes = [IsStaffOrReadOnlyAPI]

    @extend_schema(
        tags=['Children & Reports'],
        summary="Fotogalereya (Lahzalar) — bola yoki uning guruhi rasmlari",
        responses={200: ChildMomentSerializer(many=True)},
    )
    def get(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        q = Q(child=child)
        if child.group_id:
            q |= Q(child__isnull=True, group=child.group)
        qs = ChildMoment.objects.filter(q).select_related('child', 'group', 'uploaded_by')
        return Response(ChildMomentSerializer(qs, many=True, context={'request': request}).data)

    @extend_schema(
        tags=['Children & Reports'],
        summary="Yangi lahza / rasm yuklash (Tarbiyachi/Direktor)",
        request=ChildMomentSerializer,
        responses={201: ChildMomentSerializer},
    )
    def post(self, request, child_id):
        child = _get_child_for_user_or_404(request.user, child_id)
        serializer = ChildMomentSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        moment = serializer.save(
            child=child,
            group=child.group,
            uploaded_by=request.user,
        )
        return Response(ChildMomentSerializer(moment, context={'request': request}).data, status=status.HTTP_201_CREATED)


class GroupListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = GroupSerializer
    pagination_class = OptionalPageNumberPagination
    search_fields = ['name', 'room_number']

    @extend_schema(
        tags=['Groups & Attendance'],
        summary="Foydalanuvchiga tegishli guruhlar ro'yxati",
        parameters=[
            OpenApiParameter('is_extra_course', bool, description="Qo'shimcha kurslar filtri"),
            OpenApiParameter('page', int, description="Sahifalash (ixtiyoriy)"),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        qs = get_accessible_groups_queryset(self.request.user)
        extra = self.request.query_params.get('is_extra_course')
        if extra is not None:
            if str(extra).lower() in ('true', '1', 'yes'):
                qs = qs.filter(is_extra_course=True)
            elif str(extra).lower() in ('false', '0', 'no'):
                qs = qs.filter(is_extra_course=False)
        return qs


class AttendanceListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsStaffOrReadOnlyAPI]
    serializer_class = ChildAttendanceSerializer
    pagination_class = OptionalPageNumberPagination

    @extend_schema(
        tags=['Groups & Attendance'],
        summary="Bolalar davomati tarixi (oy, sana, bola va guruh bo'yicha filter)",
        parameters=[
            OpenApiParameter('child_id', int, description="Bola ID"),
            OpenApiParameter('group_id', int, description="Guruh ID"),
            OpenApiParameter('date', str, description="Aniq sana (YYYY-MM-DD)"),
            OpenApiParameter('month', int, description="Oy (1-12)"),
            OpenApiParameter('year', int, description="Yil (masalan: 2026)"),
            OpenApiParameter('status', str, description="PRESENT / EXCUSED / UNEXCUSED"),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        tags=['Groups & Attendance'],
        summary="Bola davomatini belgilash (Tarbiyachi/Direktor)",
        request=ChildAttendanceSerializer,
        responses={200: ChildAttendanceSerializer},
    )
    def post(self, request, *args, **kwargs):
        child_id = request.data.get('child')
        if not child_id:
            return Response({'detail': "`child` maydoni majburiy."}, status=status.HTTP_400_BAD_REQUEST)
        child = _get_child_for_user_or_404(request.user, child_id)
        att_date = _parse_date_param(request.data.get('date'))
        att_status = request.data.get('status', 'PRESENT')
        if att_status not in ('PRESENT', 'EXCUSED', 'UNEXCUSED'):
            return Response({'detail': "Noto'g'ri davomat holati."}, status=status.HTTP_400_BAD_REQUEST)

        att, _ = ChildAttendance.objects.update_or_create(
            child=child,
            date=att_date,
            defaults={
                'status': att_status,
                'notes': request.data.get('notes', ''),
                'marked_by': request.user,
            },
        )
        return Response(ChildAttendanceSerializer(att).data, status=status.HTTP_200_OK)

    def get_queryset(self):
        accessible_child_ids = get_accessible_children_queryset(self.request.user).values_list('id', flat=True)
        qs = ChildAttendance.objects.filter(child_id__in=accessible_child_ids).select_related(
            'child', 'child__group', 'marked_by'
        ).order_by('-date', 'child__first_name')

        params = self.request.query_params
        if params.get('child_id') and str(params['child_id']).isdigit():
            qs = qs.filter(child_id=int(params['child_id']))
        if params.get('group_id') and str(params['group_id']).isdigit():
            qs = qs.filter(child__group_id=int(params['group_id']))
        if params.get('date'):
            qs = qs.filter(date=_parse_date_param(params['date']))
        if params.get('month') and str(params['month']).isdigit():
            qs = qs.filter(date__month=int(params['month']))
        if params.get('year') and str(params['year']).isdigit():
            qs = qs.filter(date__year=int(params['year']))
        if params.get('status'):
            qs = qs.filter(status=params['status'].upper())
        return qs


# ==============================================================================
# 4. FINANCE, INVOICES, CARDS, PAYMENTS, RECEIPTS, EXPENSES
# ==============================================================================

class InvoicesListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = InvoiceSerializer
    pagination_class = OptionalPageNumberPagination

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Oylik invoyslar (to'lov talabnomalari) ro'yxati",
        parameters=[
            OpenApiParameter('child_id', int, description="Bola ID bo'yicha filter"),
            OpenApiParameter('month', int, description="Oy (1-12)"),
            OpenApiParameter('year', int, description="Yil"),
            OpenApiParameter('status', str, description="pending / paid / UNPAID / PARTIAL / PAID"),
            OpenApiParameter('page', int, description="Sahifalash (ixtiyoriy)"),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        accessible_child_ids = get_accessible_children_queryset(self.request.user).values_list('id', flat=True)
        qs = MonthlyInvoice.objects.filter(
            child_id__in=accessible_child_ids
        ).select_related('child', 'child__group').prefetch_related('payments').order_by('-year', '-month', 'child__first_name')

        params = self.request.query_params
        if params.get('child_id') and str(params['child_id']).isdigit():
            qs = qs.filter(child_id=int(params['child_id']))
        if params.get('month') and str(params['month']).isdigit():
            qs = qs.filter(month=int(params['month']))
        if params.get('year') and str(params['year']).isdigit():
            qs = qs.filter(year=int(params['year']))

        st = (params.get('status') or '').strip().lower()
        if st == 'paid':
            qs = qs.filter(status='PAID')
        elif st in ('pending', 'unpaid', 'debt'):
            qs = qs.exclude(status='PAID').exclude(child__is_mahalla=True)
        elif st == 'partial':
            qs = qs.filter(status='PARTIAL')
        return qs


class CardsListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = CardSerializer
    pagination_class = OptionalPageNumberPagination

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Foydalanuvchining bog'langan bank kartalari ro'yxati",
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ParentPaymentCard.objects.none()
        return ParentPaymentCard.objects.filter(user=self.request.user)


class AddCardView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Yangi bank kartasini bog'lash (faqat maskalangan holda saqlanadi)",
        request=AddCardRequestSerializer,
        responses={201: CardSerializer},
    )
    def post(self, request):
        serializer = AddCardRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        digits = serializer.validated_data['card_number']
        masked = _mask_card_number(digits)
        card_type = _detect_card_type(digits)

        has_existing = ParentPaymentCard.objects.filter(user=request.user).exists()
        is_default = serializer.validated_data.get('is_default', False) or not has_existing
        if is_default:
            ParentPaymentCard.objects.filter(user=request.user, is_default=True).update(is_default=False)

        card = ParentPaymentCard.objects.create(
            user=request.user,
            masked_number=masked,
            last4=digits[-4:],
            card_holder=serializer.validated_data['card_holder'].strip().upper(),
            expire_date=serializer.validated_data['expire_date'],
            card_type=card_type,
            is_default=is_default,
        )
        return Response(CardSerializer(card).data, status=status.HTTP_201_CREATED)


class DeleteCardView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Bog'langan kartani o'chirish",
        responses={200: dict},
    )
    def delete(self, request, card_id):
        card = get_object_or_404(ParentPaymentCard, pk=card_id, user=request.user)
        was_default = card.is_default
        card.delete()
        if was_default:
            next_card = ParentPaymentCard.objects.filter(user=request.user).first()
            if next_card:
                next_card.is_default = True
                next_card.save(update_fields=['is_default'])
        return Response({'success': True, 'message': "Karta muvaffaqiyatli o'chirildi."})


class MakePaymentView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Invoys bo'yicha to'lovni amalga oshirish va kvitansiya olish",
        request=MakePaymentRequestSerializer,
        responses={201: dict},
    )
    def post(self, request):
        serializer = MakePaymentRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        accessible_child_ids = get_accessible_children_queryset(request.user).values_list('id', flat=True)
        invoice = get_object_or_404(
            MonthlyInvoice.objects.select_related('child', 'child__group'),
            pk=data['invoice_id'],
            child_id__in=accessible_child_ids,
        )

        # Oldindan to'lov mavjud bo'lsa qayta to'lovni oldini olish
        adv_info = invoice.child.get_advance_payment_info(invoice.month, invoice.year)
        if adv_info:
            return Response(
                {
                    'success': False,
                    'detail': f"{invoice.child.full_name} uchun {adv_info['valid_until_str']} gacha oldindan to'lov amal qilmoqda.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        amount = data.get('amount')
        if amount is None:
            amount = invoice.remaining_debt if invoice.remaining_debt > 0 else invoice.total_amount
        if amount <= Decimal('0.00'):
            return Response(
                {'success': False, 'detail': "Ushbu invoys bo'yicha to'lanadigan qoldiq summa mavjud emas."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        card = None
        if data.get('card_id'):
            card = get_object_or_404(ParentPaymentCard, pk=data['card_id'], user=request.user)

        provider = (data.get('provider') or '').strip().lower()
        if provider in ('payme', 'click', 'click_payme'):
            payment_method = 'CLICK_PAYME'
        elif provider == 'cash' and is_admin_role(request.user):
            payment_method = 'CASH'
        elif provider == 'terminal' and is_admin_role(request.user):
            payment_method = 'TERMINAL'
        elif provider == 'bank_transfer':
            payment_method = 'BANK_TRANSFER'
        else:
            payment_method = 'CARD'

        duration_months = data.get('duration_months') or 1
        tx_id = f"MOB-{timezone.localtime(timezone.now()).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        notes_parts = []
        if data.get('notes'):
            notes_parts.append(data['notes'])
        if provider:
            notes_parts.append(f"Mobil ilova ({provider.title()})")
        elif card:
            notes_parts.append(f"Mobil ilova ({card.card_type.upper()} {card.last4})")
        else:
            notes_parts.append("Mobil ilova orqali")
        if duration_months > 1:
            notes_parts.append(f"[{duration_months} OYLIK TO'LOV]")

        payment = Payment.objects.create(
            invoice=invoice,
            amount=amount,
            payment_method=payment_method,
            duration_months=duration_months,
            transaction_id=tx_id,
            notes=" | ".join(notes_parts)[:255],
            recorded_by=request.user,
        )

        # Agar ko'p oylik oldindan to'lov bo'lsa, kelgusi oylarni ham PAID deb yopamiz
        if duration_months > 1:
            start_idx = invoice.year * 12 + (invoice.month - 1)
            for k in range(1, duration_months):
                f_idx = start_idx + k
                f_m = (f_idx % 12) + 1
                f_y = f_idx // 12
                f_inv, _ = MonthlyInvoice.objects.get_or_create(
                    child=invoice.child,
                    month=f_m,
                    year=f_y,
                    defaults={
                        'base_fee': Decimal('0.00'),
                        'discount': Decimal('0.00'),
                        'meal_rate': Decimal('0.00'),
                        'total_amount': Decimal('0.00'),
                        'paid_amount': Decimal('0.00'),
                        'status': 'PAID',
                        'notes': f"Oldindan to'langan ({duration_months} oylik mobil to'lov)",
                    },
                )
                f_inv.base_fee = Decimal('0.00')
                f_inv.total_amount = Decimal('0.00')
                f_inv.status = 'PAID'
                f_inv.save()

        invoice.refresh_from_db()

        # Foydalanuvchiga in-app bildirishnoma yaratish
        MobileNotification.objects.create(
            user=request.user,
            child=invoice.child,
            title="To'lov muvaffaqiyatli qabul qilindi",
            subtitle=f"{invoice.child.full_name} · {_format_uzs(amount)}",
            description=f"{UZ_MONTHS.get(invoice.month)} {invoice.year} oyi uchun to'lov kvitansiyasi: {tx_id}",
            notification_type='payment',
            action_label="Kvitansiyani ko'rish",
            is_unread=True,
        )

        return Response(
            {
                'success': True,
                'message': "To'lov muvaffaqiyatli amalga oshirildi.",
                'receipt_id': str(payment.id),
                'transaction_id': payment.transaction_id,
                'payment': PaymentSerializer(payment).data,
                'invoice': InvoiceSerializer(invoice).data,
            },
            status=status.HTTP_201_CREATED,
        )


class PaymentReceiptDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Payments & Finance'],
        summary="To'lov kvitansiyasi tafsilotlarini olish",
        responses={200: dict},
    )
    def get(self, request, receipt_id):
        accessible_child_ids = get_accessible_children_queryset(request.user).values_list('id', flat=True)
        payment = get_object_or_404(
            Payment.objects.select_related('invoice', 'invoice__child', 'invoice__child__group'),
            pk=receipt_id,
            invoice__child_id__in=accessible_child_ids,
        )
        kg = KindergartenSettings.get_settings()
        local_paid_at = timezone.localtime(payment.paid_at)
        return Response({
            'id': str(payment.id),
            'receipt_id': str(payment.id),
            'transaction_id': payment.transaction_id or f"HK-{payment.id}",
            'kindergarten_name': kg.name,
            'child_id': str(payment.invoice.child_id) if payment.invoice else None,
            'child_name': payment.invoice.child.full_name if payment.invoice else '',
            'group_name': payment.invoice.child.group.name if (payment.invoice and payment.invoice.child.group) else '',
            'month': f"{UZ_MONTHS.get(payment.invoice.month)} {payment.invoice.year}" if payment.invoice else '',
            'amount': float(payment.amount),
            'amount_formatted': _format_uzs(payment.amount),
            'payment_method': payment.payment_method,
            'payment_method_display': payment.get_payment_method_display(),
            'status': 'paid',
            'paid_at': local_paid_at.strftime('%Y-%m-%d %H:%M'),
            'notes': payment.notes or '',
        })


class PaymentsHistoryListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = PaymentSerializer
    pagination_class = OptionalPageNumberPagination

    @extend_schema(
        tags=['Payments & Finance'],
        summary="To'lovlar tarixi (rol va egalik bo'yicha cheklangan)",
        parameters=[
            OpenApiParameter('child_id', int),
            OpenApiParameter('month', int),
            OpenApiParameter('year', int),
            OpenApiParameter('payment_method', str),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        accessible_child_ids = get_accessible_children_queryset(self.request.user).values_list('id', flat=True)
        qs = Payment.objects.filter(
            invoice__child_id__in=accessible_child_ids
        ).select_related('invoice', 'invoice__child').order_by('-paid_at')

        params = self.request.query_params
        if params.get('child_id') and str(params['child_id']).isdigit():
            qs = qs.filter(invoice__child_id=int(params['child_id']))
        if params.get('month') and str(params['month']).isdigit():
            qs = qs.filter(paid_at__month=int(params['month']))
        if params.get('year') and str(params['year']).isdigit():
            qs = qs.filter(paid_at__year=int(params['year']))
        if params.get('payment_method'):
            qs = qs.filter(payment_method=params['payment_method'].upper())
        return qs


class ExpensesListView(generics.ListAPIView):
    """Faqat Direktor va Menejer ko'rishi mumkin bo'lgan xarajatlar (Expense) ro'yxati."""
    permission_classes = [IsAdminOrManagerAPI]
    serializer_class = ExpenseSerializer
    pagination_class = StandardResultsSetPagination
    search_fields = ['title', 'description', 'receipt_number']

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Bog'cha xarajatlari / chiqimlari ro'yxati (Direktor/Menejer)",
        parameters=[
            OpenApiParameter('month', int),
            OpenApiParameter('year', int),
            OpenApiParameter('category', str),
            OpenApiParameter('payment_method', str),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        qs = Expense.objects.select_related('created_by').order_by('-date', '-created_at')
        params = self.request.query_params
        if params.get('month') and str(params['month']).isdigit():
            qs = qs.filter(date__month=int(params['month']))
        if params.get('year') and str(params['year']).isdigit():
            qs = qs.filter(date__year=int(params['year']))
        if params.get('category'):
            qs = qs.filter(category=params['category'].upper())
        if params.get('payment_method'):
            qs = qs.filter(payment_method=params['payment_method'].upper())
        return qs


class FinanceSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Oylik moliya jamlanmasi (rolga qarab shaxsiy yoki umumiy)",
        parameters=[
            OpenApiParameter('month', int),
            OpenApiParameter('year', int),
        ],
        responses={200: dict},
    )
    def get(self, request):
        today = timezone.localdate()
        try:
            month = int(request.query_params.get('month', today.month))
            year = int(request.query_params.get('year', today.year))
        except (ValueError, TypeError):
            month, year = today.month, today.year

        accessible_child_ids = get_accessible_children_queryset(request.user).values_list('id', flat=True)
        invoices = MonthlyInvoice.objects.filter(
            child_id__in=accessible_child_ids,
            month=month,
            year=year,
        ).select_related('child')

        total_expected = Decimal('0.00')
        total_paid = Decimal('0.00')
        total_debt = Decimal('0.00')
        debtors_count = 0

        for inv in invoices:
            if inv.child.is_mahalla:
                continue
            total_expected += inv.total_amount
            total_paid += inv.paid_amount
            if inv.status != 'PAID' and inv.remaining_debt > 0 and not inv.child.is_exempt_from_billing(month, year):
                total_debt += inv.remaining_debt
                debtors_count += 1

        payload = {
            'month': month,
            'year': year,
            'month_label': f"{UZ_MONTHS.get(month, str(month))} {year}",
            'role': get_user_mobile_role(request.user),
            'total_expected': float(total_expected),
            'total_paid': float(total_paid),
            'total_debt': float(total_debt),
            'debtors_count': debtors_count,
        }

        if is_admin_role(request.user):
            monthly_exp = Expense.objects.filter(date__year=year, date__month=month).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
            monthly_income = Payment.objects.filter(paid_at__year=year, paid_at__month=month).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
            payload['monthly_income'] = float(monthly_income)
            payload['monthly_expense'] = float(monthly_exp)
            payload['net_balance'] = float(monthly_income - monthly_exp)

        return Response(payload)


# ==============================================================================
# 5. NOTIFICATIONS & SMS LOGS
# ==============================================================================

class NotificationsListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = MobileNotificationSerializer
    pagination_class = OptionalPageNumberPagination

    @extend_schema(
        tags=['Notifications & SMS'],
        summary="Foydalanuvchi bildirishnomalari ro'yxati",
        parameters=[
            OpenApiParameter('type', str, description="task / payment / report / health / event"),
            OpenApiParameter('unread_only', bool, description="Faqat o'qilmaganlar"),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return MobileNotification.objects.none()
        qs = MobileNotification.objects.filter(user=self.request.user)
        n_type = self.request.query_params.get('type')
        if n_type:
            qs = qs.filter(notification_type=n_type.lower())
        unread = self.request.query_params.get('unread_only')
        if unread and str(unread).lower() in ('true', '1', 'yes'):
            qs = qs.filter(is_unread=True)
        return qs


class MarkNotificationReadView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Notifications & SMS'],
        summary="Bildirishnomani o'qilgan deb belgilash",
        request=None,
        responses={200: dict},
    )
    def post(self, request, notification_id):
        notif = get_object_or_404(MobileNotification, pk=notification_id, user=request.user)
        if notif.is_unread:
            notif.is_unread = False
            notif.save(update_fields=['is_unread'])
        return Response({'success': True, 'id': str(notif.id), 'is_unread': False})


class MarkAllNotificationsReadView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Notifications & SMS'],
        summary="Barcha bildirishnomalarni o'qilgan deb belgilash",
        request=None,
        responses={200: dict},
    )
    def post(self, request):
        updated = MobileNotification.objects.filter(user=request.user, is_unread=True).update(is_unread=False)
        return Response({'success': True, 'updated_count': updated})


class SMSLogsListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = SMSLogSerializer
    pagination_class = OptionalPageNumberPagination

    @extend_schema(
        tags=['Notifications & SMS'],
        summary="SMS xabarlar tarixi (ota-ona faqat o'z raqamiga kelganlarni, rahbariyat barchasini ko'radi)",
        parameters=[
            OpenApiParameter('status', str, description="SENT / FAILED / SKIPPED"),
            OpenApiParameter('month', int),
            OpenApiParameter('year', int),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        qs = SMSLog.objects.select_related('sent_by').order_by('-created_at')
        if not is_admin_role(self.request.user):
            user_phone = get_user_normalized_phone(self.request.user)
            if not user_phone:
                return qs.none()
            qs = qs.filter(phone=user_phone)

        params = self.request.query_params
        if params.get('status'):
            qs = qs.filter(status=params['status'].upper())
        if params.get('month') and str(params['month']).isdigit():
            qs = qs.filter(month=int(params['month']))
        if params.get('year') and str(params['year']).isdigit():
            qs = qs.filter(year=int(params['year']))
        return qs


# ==============================================================================
# 6. MESSAGES / CHAT (Mavjud `kindergarten.models.ChatMessage` asosida)
# ==============================================================================

class ChatRoomsListView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Messages & Chat'],
        summary="Foydalanuvchi chatlari (suhbatdoshlar va guruh xonalari) ro'yxati",
        responses={200: ChatRoomSerializer(many=True)},
    )
    def get(self, request):
        rooms = _get_accessible_chat_rooms(request.user)
        result = []
        for room_id, meta in rooms.items():
            last_msg = ChatMessage.objects.filter(room_name=room_id).order_by('-created_at').first()
            unread = ChatMessage.objects.filter(
                room_name=room_id, is_read=False
            ).exclude(sender=request.user).count()

            time_str = ''
            if last_msg:
                local_dt = timezone.localtime(last_msg.created_at)
                if local_dt.date() == timezone.localdate():
                    time_str = local_dt.strftime('%H:%M')
                else:
                    time_str = local_dt.strftime('%d.%m')

            result.append({
                'id': room_id,
                'name': meta['name'],
                'role': meta['role'],
                'initials': meta['initials'],
                'last_message': last_msg.message if last_msg else '',
                'time': time_str,
                'unread': unread,
            })

        return Response(result)


class ChatMessagesListView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Messages & Chat'],
        summary="Chat xonasidagi xabarlar tarixi",
        responses={200: ChatMessageSerializer(many=True)},
    )
    def get(self, request, chat_id):
        rooms = _get_accessible_chat_rooms(request.user)
        if chat_id not in rooms:
            return Response(
                {'detail': "Ushbu chat xonasiga kirish huquqingiz yo'q."},
                status=status.HTTP_403_FORBIDDEN,
            )

        msgs = ChatMessage.objects.filter(room_name=chat_id).select_related('sender').order_by('created_at')
        # Boshqa foydalanuvchidan kelgan xabarlarni o'qilgan deb belgilaymiz
        ChatMessage.objects.filter(room_name=chat_id, is_read=False).exclude(sender=request.user).update(is_read=True)

        return Response(ChatMessageSerializer(msgs, many=True, context={'request': request}).data)


class SendChatMessageView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Messages & Chat'],
        summary="Chat xonasiga yangi xabar yuborish",
        request=SendChatMessageRequestSerializer,
        responses={201: ChatMessageSerializer},
    )
    def post(self, request, chat_id):
        rooms = _get_accessible_chat_rooms(request.user)
        if chat_id not in rooms:
            return Response(
                {'detail': "Ushbu chat xonasiga xabar yuborish huquqingiz yo'q."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = SendChatMessageRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        recipient_id = rooms[chat_id].get('recipient_id')
        recipient = User.objects.filter(id=recipient_id).first() if recipient_id else None

        msg = ChatMessage.objects.create(
            sender=request.user,
            recipient=recipient,
            room_name=chat_id,
            message=serializer.validated_data['body'],
            is_read=False,
        )
        if recipient and recipient.id != request.user.id:
            sender_name = request.user.get_full_name() or request.user.username
            send_push_to_users(
                [recipient],
                title=f"Yangi xabar: {sender_name}",
                body=msg.message[:140],
                data={'type': 'chat', 'chat_id': chat_id},
            )
        return Response(ChatMessageSerializer(msg, context={'request': request}).data, status=status.HTTP_201_CREATED)


# ==============================================================================
# 7. PAYME & CLICK ONLAYN TO'LOV SHLYUZLARI (CHECKOUT & WEBHOOKS)
# ==============================================================================

class PaymentCheckoutView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=['Payments & Finance'],
        summary="Payme yoki Click orqali onlayn to'lov havolasini yaratish",
        request=PaymentCheckoutRequestSerializer,
        responses={200: dict},
    )
    def post(self, request):
        serializer = PaymentCheckoutRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        accessible_child_ids = get_accessible_children_queryset(request.user).values_list('id', flat=True)
        invoice = get_object_or_404(
            MonthlyInvoice.objects.select_related('child'),
            pk=data['invoice_id'],
            child_id__in=accessible_child_ids,
        )
        amount = data.get('amount')
        if amount is None:
            amount = invoice.remaining_debt if invoice.remaining_debt > 0 else invoice.total_amount
        if amount <= Decimal('0.00'):
            return Response({'success': False, 'detail': "To'lanadigan qoldiq summa mavjud emas."}, status=status.HTTP_400_BAD_REQUEST)

        provider = data['provider']
        return_url = data.get('return_url', '')

        if provider == 'payme':
            if not is_payme_configured():
                return Response(
                    {
                        'success': False,
                        'configured': False,
                        'detail': "Payme Merchant sozlamalari (.env da PAYME_MERCHANT_ID va PAYME_SECRET_KEY) kiritilmagan.",
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            checkout_url = build_payme_checkout_url(invoice, amount, return_url=return_url)
        else:
            if not is_click_configured():
                return Response(
                    {
                        'success': False,
                        'configured': False,
                        'detail': "Click Shop sozlamalari (.env da CLICK_MERCHANT_ID, CLICK_SERVICE_ID, CLICK_SECRET_KEY) kiritilmagan.",
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            checkout_url = build_click_checkout_url(invoice, amount, return_url=return_url)

        return Response({
            'success': True,
            'provider': provider,
            'invoice_id': str(invoice.id),
            'amount': float(amount),
            'checkout_url': checkout_url,
        })


class PaymeWebhookView(APIView):
    """Payme Merchant API JSON-RPC 2.0 webhook."""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=['Payments & Finance'], summary="Payme Merchant JSON-RPC webhook", request=dict, responses={200: dict})
    def post(self, request):
        if not verify_payme_basic_auth(request):
            return Response(
                {
                    'jsonrpc': '2.0',
                    'id': request.data.get('id') if isinstance(request.data, dict) else None,
                    'error': {'code': -32504, 'message': {'uz': "Ruxsat etilmagan so'rov", 'ru': 'Недостаточно привилегий', 'en': 'Insufficient privilege'}},
                },
                status=status.HTTP_200_OK,
            )
        result = handle_payme_jsonrpc(request.data if isinstance(request.data, dict) else {})
        return Response(result, status=status.HTTP_200_OK)


class ClickPrepareWebhookView(APIView):
    """Click Shop API Prepare (action=0) webhook."""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=['Payments & Finance'], summary="Click Prepare webhook", request=dict, responses={200: dict})
    def post(self, request):
        payload = request.data.dict() if hasattr(request.data, 'dict') else dict(request.data)
        if not verify_click_signature(payload, is_complete=False):
            return Response({'error': -1, 'error_note': 'SIGN CHECK FAILED'})

        inv = MonthlyInvoice.objects.filter(pk=payload.get('merchant_trans_id')).first()
        if not inv:
            return Response({'error': -5, 'error_note': 'Invoice not found'})

        tx, _ = PaymentGatewayTransaction.objects.get_or_create(
            provider='click',
            provider_tx_id=str(payload.get('click_trans_id', '')),
            defaults={
                'invoice': inv,
                'amount': Decimal(str(payload.get('amount') or '0')),
                'status': 'CREATED',
                'raw_payload': payload,
            },
        )
        return Response({
            'click_trans_id': payload.get('click_trans_id'),
            'merchant_trans_id': payload.get('merchant_trans_id'),
            'merchant_prepare_id': tx.id,
            'error': 0,
            'error_note': 'Success',
        })


class ClickCompleteWebhookView(APIView):
    """Click Shop API Complete (action=1) webhook."""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=['Payments & Finance'], summary="Click Complete webhook", request=dict, responses={200: dict})
    def post(self, request):
        payload = request.data.dict() if hasattr(request.data, 'dict') else dict(request.data)
        if not verify_click_signature(payload, is_complete=True):
            return Response({'error': -1, 'error_note': 'SIGN CHECK FAILED'})

        tx = PaymentGatewayTransaction.objects.filter(
            provider='click',
            pk=payload.get('merchant_prepare_id'),
        ).select_related('invoice', 'invoice__child').first()
        if not tx:
            return Response({'error': -6, 'error_note': 'Transaction not found'})

        if int(payload.get('error') or 0) < 0:
            tx.status = 'CANCELLED'
            tx.cancelled_at = timezone.now()
            tx.save(update_fields=['status', 'cancelled_at', 'updated_at'])
            return Response({'error': -9, 'error_note': 'Transaction cancelled'})

        _finalize_gateway_payment(tx)
        return Response({
            'click_trans_id': payload.get('click_trans_id'),
            'merchant_trans_id': payload.get('merchant_trans_id'),
            'merchant_confirm_id': tx.id,
            'error': 0,
            'error_note': 'Success',
        })
