import calendar
import re
from decimal import Decimal
from typing import Optional

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from kindergarten.eskiz_service import normalize_uz_phone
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
    UserMobileProfile,
)
from .permissions import get_accessible_children_queryset, get_user_mobile_role

UZ_MONTHS = {
    1: "Yanvar",
    2: "Fevral",
    3: "Mart",
    4: "Aprel",
    5: "May",
    6: "Iyun",
    7: "Iyul",
    8: "Avgust",
    9: "Sentabr",
    10: "Oktabr",
    11: "Noyabr",
    12: "Dekabr",
}

UZ_MONTHS_LOWER = {k: v.lower() for k, v in UZ_MONTHS.items()}


def _build_abs_url(request, file_field):
    if not file_field:
        return None
    try:
        url = file_field.url
    except Exception:
        return None
    if request:
        return request.build_absolute_uri(url)
    return url


def _format_uzs(amount) -> str:
    try:
        val = int(round(Decimal(amount or 0)))
    except Exception:
        val = 0
    return f"{val:,}".replace(",", " ") + " so'm"


# ==============================================================================
# 1. AUTH & SECURITY SERIALIZERS
# ==============================================================================

class SendOTPRequestSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=30, help_text="Telefon raqam, masalan: +998901234567")

    def validate_phone(self, value):
        norm = normalize_uz_phone(value)
        if not norm:
            raise serializers.ValidationError("Noto'g'ri telefon raqam formati. Namuna: +998901234567")
        return norm


class StaffLoginRequestSerializer(serializers.Serializer):
    """Direktor, Menejer va Tarbiyachilar uchun login + parol bilan kirish."""
    username = serializers.CharField(max_length=150, help_text="Login (username) yoki telefon raqam")
    password = serializers.CharField(max_length=128, write_only=True, help_text="Parol")


class PaymentCheckoutRequestSerializer(serializers.Serializer):
    """Payme / Click onlayn to'lov havolasini yaratish."""
    invoice_id = serializers.IntegerField()
    provider = serializers.ChoiceField(choices=('payme', 'click'))
    amount = serializers.DecimalField(max_digits=20, decimal_places=2, required=False, allow_null=True)
    return_url = serializers.URLField(required=False, allow_blank=True, default='')


class VerifyOTPRequestSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=30, help_text="Telefon raqam (+998901234567)")
    code = serializers.CharField(min_length=4, max_length=6, help_text="SMS orqali kelgan OTP kod")

    def validate_phone(self, value):
        norm = normalize_uz_phone(value)
        if not norm:
            raise serializers.ValidationError("Noto'g'ri telefon raqam formati.")
        return norm

    def validate_code(self, value):
        clean = str(value).strip()
        if not clean.isdigit():
            raise serializers.ValidationError("OTP kod faqat raqamlardan iborat bo'lishi kerak.")
        return clean


class RefreshTokenRequestSerializer(serializers.Serializer):
    refresh = serializers.CharField(required=False, allow_blank=False)
    refresh_token = serializers.CharField(required=False, allow_blank=False)

    def validate(self, attrs):
        token = attrs.get('refresh') or attrs.get('refresh_token')
        if not token:
            raise serializers.ValidationError("`refresh` yoki `refresh_token` maydoni majburiy.")
        attrs['token'] = token
        return attrs


class LogoutRequestSerializer(serializers.Serializer):
    refresh = serializers.CharField(required=False, allow_blank=True)
    refresh_token = serializers.CharField(required=False, allow_blank=True)


class PinRequestSerializer(serializers.Serializer):
    pin = serializers.CharField(min_length=4, max_length=6, help_text="4 xonali xavfsizlik PIN-kodi")

    def validate_pin(self, value):
        clean = str(value).strip()
        if not clean.isdigit() or len(clean) != 4:
            raise serializers.ValidationError("PIN-kod aynan 4 ta raqamdan iborat bo'lishi kerak.")
        return clean


class PushTokenRequestSerializer(serializers.Serializer):
    push_token = serializers.CharField(max_length=512)
    device_platform = serializers.ChoiceField(choices=('android', 'ios', 'web'), required=False, default='android')


class UserProfileSerializer(serializers.ModelSerializer):
    """Flutter `UserModel.fromJson` bilan 100% mos profil serializeri."""
    id = serializers.CharField(read_only=True)
    name = serializers.SerializerMethodField()
    phone = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()
    staff_role = serializers.CharField(source='role', read_only=True)
    has_pin = serializers.SerializerMethodField()
    biometric_enabled = serializers.SerializerMethodField()
    language = serializers.SerializerMethodField()
    children_count = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'name',
            'first_name',
            'last_name',
            'phone',
            'email',
            'avatar_url',
            'role',
            'staff_role',
            'has_pin',
            'biometric_enabled',
            'language',
            'children_count',
        ]

    def get_name(self, obj) -> str:
        full = f"{obj.first_name or ''} {obj.last_name or ''}".strip()
        return full or obj.username

    def get_phone(self, obj) -> str:
        if obj.phone_number:
            norm = normalize_uz_phone(obj.phone_number)
            return f"+{norm}" if norm else obj.phone_number
        return ''

    def get_avatar_url(self, obj) -> Optional[str]:
        return _build_abs_url(self.context.get('request'), obj.avatar)

    def get_role(self, obj) -> str:
        return get_user_mobile_role(obj)

    def _get_profile(self, obj):
        try:
            return obj.mobile_profile
        except UserMobileProfile.DoesNotExist:
            return None

    def get_has_pin(self, obj) -> bool:
        profile = self._get_profile(obj)
        return profile.has_pin if profile else False

    def get_biometric_enabled(self, obj) -> bool:
        profile = self._get_profile(obj)
        return profile.biometric_enabled if profile else False

    def get_language(self, obj) -> str:
        profile = self._get_profile(obj)
        return profile.language if profile else 'uz'

    def get_children_count(self, obj) -> int:
        return get_accessible_children_queryset(obj).count()


class ProfileUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    first_name = serializers.CharField(max_length=80, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=80, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True, allow_null=True)
    biometric_enabled = serializers.BooleanField(required=False)
    language = serializers.CharField(max_length=10, required=False)
    push_token = serializers.CharField(max_length=512, required=False, allow_blank=True, allow_null=True)
    device_platform = serializers.ChoiceField(choices=('android', 'ios', 'web'), required=False)


# ==============================================================================
# 2. KINDERGARTEN, GROUPS, CHILDREN, ATTENDANCE, REPORTS, MENU, MOMENTS
# ==============================================================================

class KindergartenInfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = KindergartenSettings
        fields = [
            'name',
            'address',
            'contact_phone',
            'contact_email',
            'work_start_time',
            'work_end_time',
            'default_monthly_fee',
            'daily_meal_rate',
            'currency_symbol',
        ]


class GroupSerializer(serializers.ModelSerializer):
    age_category_display = serializers.CharField(source='get_age_category_display', read_only=True)
    primary_teacher_name = serializers.SerializerMethodField()
    assistant_teacher_name = serializers.SerializerMethodField()
    children_count = serializers.IntegerField(read_only=True)
    available_seats = serializers.IntegerField(read_only=True)
    occupancy_percent = serializers.IntegerField(read_only=True)

    class Meta:
        model = Group
        fields = [
            'id',
            'name',
            'age_category',
            'age_category_display',
            'room_number',
            'capacity',
            'monthly_fee',
            'is_extra_course',
            'primary_teacher_name',
            'assistant_teacher_name',
            'children_count',
            'available_seats',
            'occupancy_percent',
            'description',
        ]

    def get_primary_teacher_name(self, obj) -> Optional[str]:
        if obj.primary_teacher:
            return obj.primary_teacher.get_full_name() or obj.primary_teacher.username
        return None

    def get_assistant_teacher_name(self, obj) -> Optional[str]:
        if obj.assistant_teacher:
            return obj.assistant_teacher.get_full_name() or obj.assistant_teacher.username
        return None


class ChildSerializer(serializers.ModelSerializer):
    """Flutter `ChildModel.fromJson` bilan 100% mos serializer."""
    id = serializers.CharField(read_only=True)
    name = serializers.CharField(source='full_name', read_only=True)
    group_id = serializers.IntegerField(source='group.id', read_only=True, allow_null=True)
    group_name = serializers.SerializerMethodField()
    kindergarten_name = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    age = serializers.IntegerField(read_only=True)
    is_in_kindergarten = serializers.SerializerMethodField()
    arrival_time = serializers.SerializerMethodField()
    today_attendance_status = serializers.SerializerMethodField()
    teacher_name = serializers.SerializerMethodField()

    class Meta:
        model = Child
        fields = [
            'id',
            'name',
            'first_name',
            'last_name',
            'group_id',
            'group_name',
            'kindergarten_name',
            'avatar_url',
            'age',
            'gender',
            'birth_date',
            'is_in_kindergarten',
            'arrival_time',
            'today_attendance_status',
            'teacher_name',
            'parent_full_name',
            'parent_phone',
            'medical_notes',
            'is_mahalla',
        ]

    def _get_today_attendance(self, obj):
        cache_map = self.context.get('today_attendance_map')
        if cache_map is not None:
            return cache_map.get(obj.id)
        today = timezone.localdate()
        return ChildAttendance.objects.filter(child=obj, date=today).first()

    def get_group_name(self, obj) -> str:
        return obj.group.name if obj.group else "Guruhsiz"

    def get_kindergarten_name(self, obj) -> str:
        kg = self.context.get('kg_settings')
        if kg:
            return kg.name
        return getattr(settings, 'KINDERGARTEN_NAME', 'Humo Kids')

    def get_avatar_url(self, obj) -> Optional[str]:
        return _build_abs_url(self.context.get('request'), obj.photo)

    def get_is_in_kindergarten(self, obj) -> bool:
        att = self._get_today_attendance(obj)
        if not att:
            return False
        return att.status == 'PRESENT'

    def get_arrival_time(self, obj) -> Optional[str]:
        att = self._get_today_attendance(obj)
        if att and att.status == 'PRESENT' and att.created_at:
            return timezone.localtime(att.created_at).strftime('%H:%M')
        return None

    def get_today_attendance_status(self, obj) -> Optional[str]:
        att = self._get_today_attendance(obj)
        return att.status if att else None

    def get_teacher_name(self, obj) -> Optional[str]:
        if obj.group and obj.group.primary_teacher:
            t = obj.group.primary_teacher
            return t.get_full_name() or t.username
        return None


class ChildAttendanceSerializer(serializers.ModelSerializer):
    child_name = serializers.CharField(source='child.full_name', read_only=True)
    group_name = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    marked_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ChildAttendance
        fields = [
            'id',
            'child',
            'child_name',
            'group_name',
            'date',
            'status',
            'status_display',
            'notes',
            'marked_by_name',
            'created_at',
        ]
        read_only_fields = ['id', 'created_at']

    def get_group_name(self, obj) -> Optional[str]:
        return obj.child.group.name if obj.child and obj.child.group else None

    def get_marked_by_name(self, obj) -> Optional[str]:
        if obj.marked_by:
            return obj.marked_by.get_full_name() or obj.marked_by.username
        return None


class DailyReportSerializer(serializers.ModelSerializer):
    """Flutter `DailyReportModel.fromJson` bilan 100% mos serializer."""
    child_id = serializers.CharField(source='child.id', read_only=True)
    date = serializers.DateField(format='%Y-%m-%d', required=False)

    class Meta:
        model = ChildDailyReport
        fields = [
            'id',
            'child_id',
            'date',
            'mood',
            'sleep_duration',
            'meals_score',
            'activities_completed',
            'teacher_comment',
            'updated_at',
        ]
        read_only_fields = ['id', 'child_id', 'updated_at']


class FoodMenuItemSerializer(serializers.ModelSerializer):
    """Flutter `FoodMenuItem.fromJson` bilan 100% mos serializer."""
    id = serializers.CharField(read_only=True)

    class Meta:
        model = DailyFoodMenu
        fields = [
            'id',
            'date',
            'group',
            'meal_type',
            'time',
            'title',
            'description',
            'calories',
            'is_completed',
        ]


class DailyActivitySerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = DailyActivity
        fields = [
            'id',
            'date',
            'group',
            'time',
            'title',
            'description',
            'teacher_name',
            'status',
            'status_display',
        ]


class ChildMomentSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    image_url = serializers.SerializerMethodField()
    child_name = serializers.CharField(source='child.full_name', read_only=True, allow_null=True)
    group_name = serializers.CharField(source='group.name', read_only=True, allow_null=True)
    uploaded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ChildMoment
        fields = [
            'id',
            'child',
            'child_name',
            'group',
            'group_name',
            'title',
            'caption',
            'image',
            'image_url',
            'taken_at',
            'uploaded_by_name',
        ]
        extra_kwargs = {'image': {'write_only': True, 'required': False}}

    def get_image_url(self, obj) -> Optional[str]:
        return _build_abs_url(self.context.get('request'), obj.image)

    def get_uploaded_by_name(self, obj) -> Optional[str]:
        if obj.uploaded_by:
            return obj.uploaded_by.get_full_name() or obj.uploaded_by.username
        return None


# ==============================================================================
# 3. FINANCE, INVOICES, CARDS, PAYMENTS, EXPENSES
# ==============================================================================

class InvoiceSerializer(serializers.ModelSerializer):
    """Flutter `InvoiceModel.fromJson` bilan to'liq mos va batafsil moliya maydonlariga ega serializer."""
    id = serializers.CharField(read_only=True)
    child_id = serializers.CharField(source='child.id', read_only=True)
    child_name = serializers.CharField(source='child.full_name', read_only=True)
    group_name = serializers.SerializerMethodField()
    month = serializers.SerializerMethodField()
    month_num = serializers.IntegerField(source='month', read_only=True)
    amount = serializers.SerializerMethodField()
    amount_formatted = serializers.SerializerMethodField()
    remaining_debt = serializers.DecimalField(max_digits=20, decimal_places=2, read_only=True)
    status = serializers.SerializerMethodField()
    raw_status = serializers.CharField(source='status', read_only=True)
    deadline = serializers.SerializerMethodField()
    receipt_id = serializers.SerializerMethodField()
    is_mahalla = serializers.BooleanField(source='child.is_mahalla', read_only=True)
    is_exempt = serializers.SerializerMethodField()

    class Meta:
        model = MonthlyInvoice
        fields = [
            'id',
            'child_id',
            'child_name',
            'group_name',
            'month',
            'month_num',
            'year',
            'amount',
            'amount_formatted',
            'base_fee',
            'discount',
            'recalculation_amount',
            'excused_days_count',
            'total_amount',
            'paid_amount',
            'remaining_debt',
            'status',
            'raw_status',
            'deadline',
            'receipt_id',
            'is_mahalla',
            'is_exempt',
            'notes',
        ]

    def get_group_name(self, obj) -> Optional[str]:
        return obj.child.group.name if obj.child and obj.child.group else None

    def get_month(self, obj) -> str:
        return f"{UZ_MONTHS.get(obj.month, str(obj.month))} {obj.year}"

    def get_amount(self, obj) -> float:
        # Agar to'lanmagan/qisman bo'lsa qoldiq qarzni, to'langan bo'lsa jami summani ko'rsatamiz
        if obj.status != 'PAID' and obj.remaining_debt > 0:
            return float(obj.remaining_debt)
        return float(obj.total_amount)

    def get_amount_formatted(self, obj) -> str:
        return _format_uzs(self.get_amount(obj))

    def get_status(self, obj) -> str:
        if obj.status == 'PAID' or obj.remaining_debt <= 0 or obj.child.is_exempt_from_billing(obj.month, obj.year):
            return 'paid'
        return 'pending'

    def get_deadline(self, obj) -> str:
        if obj.due_date:
            m_name = UZ_MONTHS_LOWER.get(obj.due_date.month, str(obj.due_date.month))
            return f"{obj.due_date.day}-{m_name} {obj.due_date.year}"
        last_day = min(28, calendar.monthrange(obj.year, obj.month)[1])
        m_name = UZ_MONTHS_LOWER.get(obj.month, str(obj.month))
        return f"{last_day}-{m_name} {obj.year}"

    def get_receipt_id(self, obj) -> Optional[str]:
        latest = obj.payments.order_by('-paid_at').first()
        return str(latest.id) if latest else None

    def get_is_exempt(self, obj) -> bool:
        return obj.child.is_exempt_from_billing(obj.month, obj.year)


class CardSerializer(serializers.ModelSerializer):
    """Flutter `CardModel.fromJson` bilan 100% mos serializer."""
    id = serializers.CharField(read_only=True)
    card_number = serializers.CharField(source='masked_number', read_only=True)
    type = serializers.CharField(source='card_type', read_only=True)

    class Meta:
        model = ParentPaymentCard
        fields = ['id', 'card_number', 'card_holder', 'expire_date', 'type', 'is_default']


class AddCardRequestSerializer(serializers.Serializer):
    card_number = serializers.CharField(max_length=32)
    expire_date = serializers.CharField(max_length=10, help_text="MM/YY formatda, masalan: 12/28")
    card_holder = serializers.CharField(max_length=120)
    is_default = serializers.BooleanField(required=False, default=False)

    def validate_card_number(self, value):
        digits = re.sub(r'\D', '', str(value or ''))
        if len(digits) != 16:
            raise serializers.ValidationError("Karta raqami aynan 16 ta raqamdan iborat bo'lishi kerak.")
        return digits

    def validate_expire_date(self, value):
        clean = str(value or '').strip()
        if not re.match(r'^(0[1-9]|1[0-2])/\d{2}$', clean):
            raise serializers.ValidationError("Amal qilish muddati MM/YY formatida bo'lishi kerak (masalan: 12/28).")
        return clean


class MakePaymentRequestSerializer(serializers.Serializer):
    invoice_id = serializers.IntegerField()
    card_id = serializers.IntegerField(required=False, allow_null=True)
    provider = serializers.CharField(max_length=40, required=False, allow_blank=True, allow_null=True)
    amount = serializers.DecimalField(max_digits=20, decimal_places=2, required=False, allow_null=True)
    duration_months = serializers.IntegerField(min_value=1, max_value=36, required=False, default=1)
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')


class PaymentSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    invoice_id = serializers.IntegerField(source='invoice.id', read_only=True, allow_null=True)
    child_id = serializers.SerializerMethodField()
    child_name = serializers.SerializerMethodField()
    payment_method_display = serializers.CharField(source='get_payment_method_display', read_only=True)
    amount_formatted = serializers.SerializerMethodField()
    month_label = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            'id',
            'invoice_id',
            'child_id',
            'child_name',
            'amount',
            'amount_formatted',
            'payment_method',
            'payment_method_display',
            'duration_months',
            'transaction_id',
            'month_label',
            'reason',
            'notes',
            'paid_at',
        ]

    def get_child_id(self, obj) -> Optional[str]:
        if obj.invoice and obj.invoice.child_id:
            return str(obj.invoice.child_id)
        return None

    def get_child_name(self, obj) -> str:
        if obj.invoice and obj.invoice.child:
            return obj.invoice.child.full_name
        if obj.temporary_child:
            return obj.temporary_child.full_name
        return "Noma'lum"

    def get_amount_formatted(self, obj) -> str:
        return _format_uzs(obj.amount)

    def get_month_label(self, obj) -> Optional[str]:
        if obj.invoice:
            return f"{UZ_MONTHS.get(obj.invoice.month, obj.invoice.month)} {obj.invoice.year}"
        return None


class ExpenseSerializer(serializers.ModelSerializer):
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    payment_method_display = serializers.CharField(source='get_payment_method_display', read_only=True)
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Expense
        fields = [
            'id',
            'title',
            'amount',
            'category',
            'category_display',
            'payment_method',
            'payment_method_display',
            'date',
            'description',
            'receipt_number',
            'created_by_name',
            'created_at',
        ]

    def get_created_by_name(self, obj) -> Optional[str]:
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


# ==============================================================================
# 4. NOTIFICATIONS, SMS LOGS & MESSAGES / CHAT
# ==============================================================================

class MobileNotificationSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    type = serializers.CharField(source='notification_type', read_only=True)
    time = serializers.SerializerMethodField()

    class Meta:
        model = MobileNotification
        fields = [
            'id',
            'title',
            'subtitle',
            'description',
            'type',
            'time',
            'is_unread',
            'is_task_done',
            'action_label',
            'child',
            'created_at',
        ]

    def get_time(self, obj) -> str:
        local_dt = timezone.localtime(obj.created_at)
        today = timezone.localdate()
        if local_dt.date() == today:
            return f"Bugun, {local_dt.strftime('%H:%M')}"
        if (today - local_dt.date()).days == 1:
            return f"Kecha, {local_dt.strftime('%H:%M')}"
        m_name = UZ_MONTHS_LOWER.get(local_dt.month, str(local_dt.month))
        return f"{local_dt.day}-{m_name}"


class SMSLogSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    sent_by_name = serializers.SerializerMethodField()

    class Meta:
        model = SMSLog
        fields = [
            'id',
            'phone',
            'parent_name',
            'child_names',
            'month',
            'year',
            'debt_amount',
            'message',
            'status',
            'status_display',
            'provider_message_id',
            'error_message',
            'sent_by_name',
            'created_at',
        ]

    def get_sent_by_name(self, obj) -> Optional[str]:
        if obj.sent_by:
            return obj.sent_by.get_full_name() or obj.sent_by.username
        return None


class ChatRoomSerializer(serializers.Serializer):
    id = serializers.CharField()
    name = serializers.CharField()
    role = serializers.CharField()
    initials = serializers.CharField()
    last_message = serializers.CharField(allow_blank=True)
    time = serializers.CharField(allow_blank=True)
    unread = serializers.IntegerField()


class ChatMessageSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)
    text = serializers.CharField(source='message', read_only=True)
    sender_id = serializers.CharField(source='sender.id', read_only=True)
    sender_name = serializers.SerializerMethodField()
    sender_role = serializers.CharField(source='sender.get_role_display', read_only=True)
    is_me = serializers.SerializerMethodField()
    time = serializers.SerializerMethodField()

    class Meta:
        model = ChatMessage
        fields = [
            'id',
            'room_name',
            'sender_id',
            'sender_name',
            'sender_role',
            'text',
            'message',
            'is_me',
            'is_read',
            'time',
            'created_at',
        ]

    def get_sender_name(self, obj) -> str:
        return obj.sender.get_full_name() or obj.sender.username

    def get_is_me(self, obj) -> bool:
        req = self.context.get('request')
        return bool(req and req.user and req.user.id == obj.sender_id)

    def get_time(self, obj) -> str:
        return timezone.localtime(obj.created_at).strftime('%H:%M')


class SendChatMessageRequestSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=2000, required=False, allow_blank=False)
    message = serializers.CharField(max_length=2000, required=False, allow_blank=False)

    def validate(self, attrs):
        body = (attrs.get('text') or attrs.get('message') or '').strip()
        if not body:
            raise serializers.ValidationError("Xabar matni bo'sh bo'lishi mumkin emas.")
        attrs['body'] = body
        return attrs
