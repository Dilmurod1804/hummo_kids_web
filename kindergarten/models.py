from django.db import models
from django.db.models import Q
from django.contrib.auth.models import AbstractUser
from django.utils import timezone
from decimal import Decimal

EXTRA_COURSE_KEYWORDS = [
    'taekvondo', 'taekwondo', 'tekvando',
    'gimnastika', 'gymnast',
    'mental', 'mental arifmetika',
]

def get_extra_course_q(prefix=''):
    """
    Q obyekti orqali qo'shimcha kurslarni (Taekvondo, Gimnastika, Mental arifmetika)
    nomi yoki is_extra_course bayrog'i bo'yicha filter qilish.
    prefix: masalan 'child__group__' yoki 'group__' yoki ''
    """
    field_flag = f"{prefix}is_extra_course"
    field_name = f"{prefix}name__icontains"
    q = Q(**{field_flag: True})
    for kw in EXTRA_COURSE_KEYWORDS:
        q |= Q(**{field_name: kw})
    return q


class User(AbstractUser):
    ROLE_CHOICES = (
        ('DIRECTOR', 'Direktor'),
        ('MANAGER', 'Menejer'),
        ('TEACHER', 'Tarbiyachi'),
        ('ASSISTANT', 'Yordamchi tarbiyachi / Enaga'),
        ('NURSE', 'Hamshira'),
        ('COOK', 'Oshpaz'),
        ('SECURITY', 'Qorovul'),
        ('OTHER', 'Boshqa xodim'),
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='TEACHER')
    custom_position = models.CharField(max_length=100, blank=True, null=True, verbose_name="Lavozim nomi")
    salary = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name="Oylik Maosh")
    work_start_time = models.TimeField(
        default="08:00",
        blank=True,
        null=True,
        verbose_name="Ish boshlanish vaqti",
        help_text="Xodimning shaxsiy kelish vaqti (masalan: 08:00)"
    )
    work_end_time = models.TimeField(
        default="18:00",
        blank=True,
        null=True,
        verbose_name="Ish tugash vaqti",
        help_text="Xodimning shaxsiy ishdan ketish vaqti (masalan: 18:00)"
    )
    penalty_rate_tier1 = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('10.00'),
        verbose_name="1-darajali shtraf foizi (%)",
        help_text="Belgilangan daqiqagacha kechikish uchun kunlik maoshdan foiz"
    )
    penalty_rate_tier2 = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('20.00'),
        verbose_name="2-darajali shtraf foizi (%)",
        help_text="Belgilangan daqiqadan oshgan kechikish uchun kunlik maoshdan foiz"
    )
    late_grace_period_minutes = models.PositiveIntegerField(
        default=15,
        verbose_name="1-darajali kechikish chegarasi (daqiqa)",
        help_text="Necha daqiqagacha kechikish 1-darajali hisoblanishi (default: 15 daqiqa)"
    )
    working_days = models.JSONField(
        default=list,
        blank=True,
        verbose_name="Ish kunlari",
        help_text="Xodimning ish kunlari (1: Dushanba .. 7: Yakshanba)"
    )
    phone_number = models.CharField(max_length=25, blank=True, null=True)
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True)
    face_image = models.ImageField(upload_to='face_registrations/', blank=True, null=True, verbose_name="Face ID Etalon Rasm")
    face_embedding = models.TextField(
        blank=True,
        null=True,
        verbose_name="Face ID Embedding (JSON)",
        help_text="128-d yoki 512-d AI yuz embedding vektori (JSON formatida)"
    )
    face_enrolled_at = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name="Yuz ro'yxatdan o'tgan vaqt"
    )
    initial_password = models.CharField(max_length=128, blank=True, null=True, verbose_name="Berilgan boshlang'ich parol")
    created_at = models.DateTimeField(auto_now_add=True)

    def get_face_embedding(self):
        """128-d yoki 512-d embedding vektorini float list ko'rinishida qaytaradi."""
        if not self.face_embedding:
            return None
        try:
            import json as _json
            return _json.loads(self.face_embedding)
        except Exception:
            return None

    def set_face_embedding(self, embedding_vec):
        """Embedding vektorini JSON formatida saqlaydi."""
        if embedding_vec is None:
            self.face_embedding = None
        else:
            import json as _json
            self.face_embedding = _json.dumps([float(x) for x in embedding_vec])

    def get_working_days_list(self):
        """Hafta kunlari ro'yxatini int formatida qaytaradi (1: Du .. 7: Ya). Standart: [1, 2, 3, 4, 5] (Dushanba-Juma)."""
        if not self.working_days:
            return [1, 2, 3, 4, 5]
        try:
            return [int(d) for d in self.working_days]
        except (ValueError, TypeError):
            return [1, 2, 3, 4, 5]

    def is_working_day(self, check_date=None):
        """Berilgan sana (default: bugun) xodimning belgilangan ish kuniga to'g'ri kelishini tekshiradi."""
        from datetime import datetime as _dt
        if check_date is None:
            check_date = timezone.localtime(timezone.now()).date()
        elif isinstance(check_date, _dt):
            check_date = timezone.localtime(check_date).date()
        iso_day = check_date.isoweekday()  # 1 = Dushanba, 7 = Yakshanba
        return iso_day in self.get_working_days_list()

    @property
    def working_days_display(self):
        """Ish kunlarining tushunarli qisqa matnli ko'rinishi."""
        day_names = {
            1: 'Du',
            2: 'Se',
            3: 'Ch',
            4: 'Pa',
            5: 'Ju',
            6: 'Sh',
            7: 'Ya'
        }
        days = sorted(self.get_working_days_list())
        if len(days) == 5 and days == [1, 2, 3, 4, 5]:
            return "Du - Ju"
        if len(days) == 6 and days == [1, 2, 3, 4, 5, 6]:
            return "Du - Shan"
        if len(days) == 7:
            return "Har kuni (7 kun)"
        return ", ".join(day_names.get(d, str(d)) for d in days)

    @property
    def is_director(self):
        return self.role == 'DIRECTOR' or self.is_superuser

    @property
    def is_manager(self):
        return self.role == 'MANAGER'

    @property
    def is_teacher(self):
        return self.role == 'TEACHER'

    @property
    def is_other_staff(self):
        return self.role not in ['DIRECTOR', 'MANAGER', 'TEACHER'] and not self.is_superuser

    @property
    def can_manage_all(self):
        """Faqat Direktor va Superuser barcha bo'limlarni boshqara oladi. Menejer kirish huquqiga ega emas."""
        return self.is_director or self.is_superuser

    @property
    def can_access_finance(self):
        """Moliya bo'limiga kirish huquqi (Menejer kira olmaydi)."""
        return self.is_director or self.is_superuser

    @property
    def can_access_groups(self):
        """Guruhlarni boshqarish huquqi (Menejer kira olmaydi)."""
        return self.is_director or self.is_superuser

    @property
    def can_access_settings(self):
        """Bog'cha sozlamalariga kirish huquqi (Menejer kira olmaydi)."""
        return self.is_director or self.is_superuser

    @property
    def can_access_face_id(self):
        """Face ID tizimidan foydalanish huquqi (Menejer va barcha xodimlar)."""
        return True

    @property
    def position_display(self):
        return self.custom_position if self.custom_position else self.get_role_display()

    @property
    def assigned_group(self):
        """Teacher's assigned group (primary or assistant)"""
        return self.primary_groups.first() or self.assistant_groups.first()

    @property
    def has_assigned_group(self):
        return self.is_teacher and (self.primary_groups.exists() or self.assistant_groups.exists())

    @property
    def average_rating(self):
        """Xodimning o'rtacha reyting balli (1.0 dan 5.0 gacha)"""
        agg = self.ratings.aggregate(avg=models.Avg('score'))
        if agg['avg'] is not None:
            return round(float(agg['avg']), 1)
        return None

    @property
    def ratings_count(self):
        return self.ratings.count()

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.position_display})"


from django.conf import settings

class KindergartenSettings(models.Model):
    name = models.CharField(max_length=150, default=getattr(settings, 'KINDERGARTEN_NAME', "Humo Kids International Kindergarten"))
    address = models.CharField(max_length=255, default=getattr(settings, 'KINDERGARTEN_ADDRESS', "Tashkent city, Chilanzar district, 5th block"))
    latitude = models.FloatField(default=getattr(settings, 'KINDERGARTEN_LAT', 41.311081), help_text="Kindergarten GPS Latitude from .env")
    longitude = models.FloatField(default=getattr(settings, 'KINDERGARTEN_LON', 69.240562), help_text="Kindergarten GPS Longitude from .env")
    geofence_radius = models.IntegerField(default=80, help_text="Geofence ruxsat etilgan masofa (metrda)")
    geofence_radius_meters = models.FloatField(default=80.0, help_text="Allowed radius in meters")
    work_start_time = models.TimeField(default="08:00", help_text="Ish boshlanish vaqti (masalan: 08:00)")
    work_end_time = models.TimeField(default="18:00", help_text="Ish tugash vaqti (masalan: 18:00)")
    daily_meal_rate = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal(str(getattr(settings, 'DAILY_MEAL_RATE', 25000.00))), help_text="Meal cost deducted per excused absent day")
    default_monthly_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal(str(getattr(settings, 'DEFAULT_MONTHLY_FEE', 2500000.00))), help_text="Standard monthly tuition fee")
    currency_symbol = models.CharField(max_length=15, default=getattr(settings, 'CURRENCY_SYMBOL', "UZS"))
    contact_phone = models.CharField(max_length=25, default="+998 71 200 00 00")
    contact_email = models.EmailField(default="info@humokids.uz")
    manager_username = models.CharField(max_length=150, default="manager", help_text="Shared manager login username")
    manager_password = models.CharField(max_length=128, default="humomanager2026", help_text="Manager login password")

    # ── Xodimlar Jarimalari va Cheklovlari (Penalty & Deduction Settings) ──
    PENALTY_MODE_CHOICES = (
        ('PERCENTAGE', 'Foizli stavka (Kunlik maoshdan %)'),
        ('FIXED_PER_MINUTE', 'Har bir minut uchun qat’iy summa (UZS)'),
        ('HYBRID', 'Gibrid (Kunlik foiz + Minutlik stavka)'),
    )
    penalty_calc_mode = models.CharField(
        max_length=20,
        choices=PENALTY_MODE_CHOICES,
        default='PERCENTAGE',
        verbose_name="Jarima hisoblash usuli",
        help_text="Kechikish va erta ketish jarimasi qaysi uslubda hisoblanishi"
    )
    # Kechikish parametrlari
    late_penalty_per_minute = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Har bir kechikkan minut uchun jarima (UZS)",
        help_text="Minutlik hisoblanganda 1 minut kechikish uchun ushlab qolinadigan summa"
    )
    late_grace_period_minutes = models.PositiveIntegerField(
        default=15,
        verbose_name="Kechikish imtiyozli/1-daraja chegarasi (minut)",
        help_text="Necha minutgacha 1-darajali foiz hisoblanishi (default: 15 minut)"
    )
    late_penalty_tier1_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('10.00'),
        verbose_name="1-darajali kechikish jarima foizi (%)",
        help_text="Chegara ichidagi kechikish uchun kunlik maoshdan foiz (default: 10%)"
    )
    late_penalty_tier2_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('20.00'),
        verbose_name="2-darajali kechikish jarima foizi (%)",
        help_text="Chegaradan oshgan kechikish uchun kunlik maoshdan foiz (default: 20%)"
    )

    # Erta ketish parametrlari
    early_leave_penalty_per_minute = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Har bir erta ketgan minut uchun jarima (UZS)",
        help_text="Minutlik hisoblanganda 1 minut barvaqt ketish uchun ushlab qolinadigan summa"
    )
    early_leave_grace_period_minutes = models.PositiveIntegerField(
        default=15,
        verbose_name="Erta ketish imtiyozli/1-daraja chegarasi (minut)",
        help_text="Necha minutgacha 1-darajali foiz hisoblanishi (default: 15 minut)"
    )
    early_leave_tier1_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('10.00'),
        verbose_name="1-darajali erta ketish jarima foizi (%)",
        help_text="Chegara ichidagi erta ketish uchun kunlik maoshdan foiz (default: 10%)"
    )
    early_leave_tier2_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('20.00'),
        verbose_name="2-darajali erta ketish jarima foizi (%)",
        help_text="Chegaradan oshgan erta ketish uchun kunlik maoshdan foiz (default: 20%)"
    )

    # Oylik maksimal ushlab qolish foizi limiti
    max_penalty_percent_limit = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('50.00'),
        verbose_name="Oylik maksimal ushlab qolish foizi limiti (%)",
        help_text="Oylik maoshga nisbatan barcha jarimalarning maksimal ruxsat etilgan foizi (standart: 50%)"
    )

    class Meta:
        verbose_name = "Kindergarten Settings"
        verbose_name_plural = "Kindergarten Settings"

    def save(self, *args, **kwargs):
        if self.geofence_radius is not None:
            self.geofence_radius_meters = float(self.geofence_radius)
        elif self.geofence_radius_meters is not None:
            self.geofence_radius = int(self.geofence_radius_meters)
        super().save(*args, **kwargs)

    @classmethod
    def get_settings(cls):
        obj = cls.objects.first()
        if not obj:
            obj = cls.objects.create(id=1, geofence_radius=80, geofence_radius_meters=80.0)
        return obj

    def __str__(self):
        return self.name


class Group(models.Model):
    AGE_CATEGORIES = (
        ('JUNIOR', 'Junior Group (Kichik guruh / 2-3 yosh)'),
        ('MIDDLE', 'Middle Group (O‘rta guruh / 4-5 yosh)'),
        ('PREPARATORY', 'Preparatory Group (Tayyorlov / 6-7 yosh)'),
    )
    name = models.CharField(max_length=100)
    age_category = models.CharField(max_length=20, choices=AGE_CATEGORIES, default='JUNIOR')
    room_number = models.CharField(max_length=20, blank=True, null=True)
    capacity = models.PositiveIntegerField(default=25)
    monthly_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('2500000.00'))
    is_extra_course = models.BooleanField(
        default=False,
        verbose_name="Qo'shimcha to'garak / kurs (Taekvondo, Gimnastika va h.k.)",
        help_text="Belgilansa, ushbu guruh asosiy bog'cha hisobotlaridan ajratiladi va alohida kurslar hisobotida ko'rsatiladi."
    )
    primary_teacher = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='primary_groups')
    assistant_teacher = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assistant_groups')
    description = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_course(self):
        """Ushbu guruh qo'shimcha to'garak/kurs (Taekvondo, Gimnastika, Mental arifmetika) ekanligini tekshirish"""
        if self.is_extra_course:
            return True
        name_lower = (self.name or '').lower()
        return any(k in name_lower for k in EXTRA_COURSE_KEYWORDS)

    def save(self, *args, **kwargs):
        if not self.is_extra_course:
            name_lower = (self.name or '').lower()
            if any(k in name_lower for k in EXTRA_COURSE_KEYWORDS):
                self.is_extra_course = True
        super().save(*args, **kwargs)

    @property
    def children_count(self):
        return self.children.filter(is_active=True, is_archived=False).count()

    @property
    def available_seats(self):
        """Guruhdagi bo'sh o'rinlar soni"""
        return max(0, self.capacity - self.children_count)

    @property
    def occupancy_percent(self):
        """Bandlik foizi"""
        if self.capacity > 0:
            return min(100, round((self.children_count / self.capacity) * 100))
        return 0

    @property
    def is_full(self):
        """Guruh to'lganmi"""
        return self.children_count >= self.capacity

    def __str__(self):
        return f"{self.name} ({self.get_age_category_display()})"


class Child(models.Model):
    GENDER_CHOICES = (
        ('M', 'Boy (O‘g‘il bola)'),
        ('F', 'Girl (Qiz bola)'),
    )
    first_name = models.CharField(max_length=60)
    last_name = models.CharField(max_length=60)
    birth_date = models.DateField()
    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, default='M')
    group = models.ForeignKey(Group, on_delete=models.SET_NULL, null=True, blank=True, related_name='children')
    parent_full_name = models.CharField(max_length=120)
    parent_phone = models.CharField(max_length=25)
    parent_email = models.EmailField(blank=True, null=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    emergency_contact = models.CharField(max_length=100, blank=True, null=True)
    medical_notes = models.TextField(blank=True, null=True, help_text="Allergies, chronic conditions, special diets, medications")
    photo = models.ImageField(upload_to='children_photos/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    is_archived = models.BooleanField(default=False, db_index=True, verbose_name="Arxivlanganmi")
    is_mahalla = models.BooleanField(default=False, db_index=True, verbose_name="Mahalladan (To'lovdan ozod)")
    archived_at = models.DateTimeField(null=True, blank=True, verbose_name="Arxivlangan sana")
    archived_reason = models.CharField(max_length=255, blank=True, null=True, verbose_name="Arxivlash sababi")
    enrollment_date = models.DateField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    def archive(self, reason=None):
        self.is_archived = True
        self.archived_at = timezone.now()
        self.is_active = False
        if reason:
            self.archived_reason = reason
        self.save(update_fields=['is_archived', 'archived_at', 'is_active', 'archived_reason'])

    def restore(self):
        self.is_archived = False
        self.archived_at = None
        self.archived_reason = None
        self.is_active = True
        self.save(update_fields=['is_archived', 'archived_at', 'is_active', 'archived_reason'])

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def active_annual_payment(self):
        """Bolaning so'nggi 365 kun ichida amalga oshirilgan yillik to'lovi"""
        from datetime import timedelta
        cutoff = timezone.now() - timedelta(days=365)
        from django.apps import apps
        from django.db.models import Q
        Payment = apps.get_model('kindergarten', 'Payment')
        return Payment.objects.filter(
            invoice__child=self,
            paid_at__gte=cutoff
        ).filter(
            Q(payment_method='ANNUAL') | Q(reason__icontains="[YILLIK TO'LOV]") | Q(notes__icontains="[YILLIK TO'LOV]") | Q(duration_months__gte=12)
        ).order_by('-paid_at').first()

    @property
    def is_annual_paid(self):
        """Bola uchun 1 yillik to'lov amal qilyaptimi"""
        return self.active_annual_payment is not None

    @property
    def annual_payment_valid_until(self):
        """Yillik to'lovning amal qilish tugash sanasi"""
        from datetime import timedelta
        ap = self.active_annual_payment
        if ap and ap.paid_at:
            return (ap.paid_at + timedelta(days=365)).date()
        return None

    def get_advance_payment_info(self, month=None, year=None):
        """
        Bolaning oldindan to'langan oylari (duration_months > 1 yoki yillik to'lov) haqida ma'lumot beradi.
        Agar month va year berilgan bo'lsa, aynan shu oy oldindan to'lov bilan qoplanganligini tekshiradi.
        """
        from django.apps import apps
        Payment = apps.get_model('kindergarten', 'Payment')

        adv_payments = Payment.objects.filter(
            invoice__child=self
        ).filter(duration_months__gt=1).order_by('-paid_at')

        target_idx = (year * 12 + (month - 1)) if (month and year) else None

        for p in adv_payments:
            if not p.invoice:
                continue
            dur = p.duration_months or 1
            start_m = p.invoice.month
            start_y = p.invoice.year
            start_idx = start_y * 12 + (start_m - 1)
            end_idx = start_idx + dur - 1

            if target_idx is not None:
                if start_idx <= target_idx <= end_idx:
                    end_m = (end_idx % 12) + 1
                    end_y = end_idx // 12
                    return {
                        'payment': p,
                        'duration_months': dur,
                        'start_month': start_m,
                        'start_year': start_y,
                        'end_month': end_m,
                        'end_year': end_y,
                        'valid_until_str': f"{end_m:02d}.{end_y}"
                    }
            else:
                now = timezone.now().date()
                curr_idx = now.year * 12 + (now.month - 1)
                if start_idx <= curr_idx <= end_idx:
                    end_m = (end_idx % 12) + 1
                    end_y = end_idx // 12
                    return {
                        'payment': p,
                        'duration_months': dur,
                        'start_month': start_m,
                        'start_year': start_y,
                        'end_month': end_m,
                        'end_year': end_y,
                        'valid_until_str': f"{end_m:02d}.{end_y}"
                    }

        ap = self.active_annual_payment
        if ap:
            if target_idx is not None:
                if ap.invoice:
                    a_start = ap.invoice.year * 12 + (ap.invoice.month - 1)
                    a_dur = max(ap.duration_months or 12, 12)
                    a_end = a_start + a_dur - 1
                    if a_start <= target_idx <= a_end:
                        end_m = (a_end % 12) + 1
                        end_y = a_end // 12
                        return {
                            'payment': ap,
                            'duration_months': a_dur,
                            'valid_until_str': f"{end_m:02d}.{end_y}"
                        }
                elif ap.paid_at:
                    from datetime import date as _date
                    target_date = _date(year, month, 1)
                    valid_until = self.annual_payment_valid_until
                    if valid_until and ap.paid_at.date().replace(day=1) <= target_date <= valid_until:
                        return {
                            'payment': ap,
                            'duration_months': 12,
                            'valid_until_str': valid_until.strftime('%d.%m.%Y')
                        }
            else:
                return {
                    'payment': ap,
                    'duration_months': 12,
                    'valid_until_str': self.annual_payment_valid_until.strftime('%d.%m.%Y') if self.annual_payment_valid_until else '1 yil'
                }

        return None

    def is_exempt_from_billing(self, month, year):
        """Ushbu oy va yil uchun bolaga to'lov talab qilinmaydimi (oldindan to'langanmi yoki mahalla)"""
        if getattr(self, 'is_mahalla', False):
            return True
        return self.get_advance_payment_info(month, year) is not None

    @property
    def age(self):
        today = timezone.now().date()
        return today.year - self.birth_date.year - ((today.month, today.day) < (self.birth_date.month, self.birth_date.day))

    def __str__(self):
        group_name = self.group.name if self.group else "Guruhsiz"
        return f"{self.full_name} - {group_name}"


class ChildAttendance(models.Model):
    STATUS_CHOICES = (
        ('PRESENT', 'Present (Keldi)'),
        ('EXCUSED', 'Excused Absence (Sababli)'),
        ('UNEXCUSED', 'Unexcused Absence (Sababsiz)'),
    )
    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name='attendances')
    date = models.DateField(default=timezone.now)
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='PRESENT')
    marked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('child', 'date')
        ordering = ['-date', 'child__first_name']

    def __str__(self):
        return f"{self.child.full_name} [{self.date}] - {self.get_status_display()}"


class StaffAttendance(models.Model):
    STATUS_CHOICES = (
        ('VERIFIED', 'Verified (Hududda va Tasdiqlangan)'),
        ('REJECTED_GEOFENCE', 'Rejected (Hududdan tashqarida)'),
        ('ON_TIME', 'On Time (Vaqtida)'),
        ('LATE', 'Late (Kechikkan)'),
    )
    teacher = models.ForeignKey(User, on_delete=models.CASCADE, related_name='staff_attendances')
    date = models.DateField(default=timezone.now)
    check_in_time = models.TimeField(null=True, blank=True)
    check_out_time = models.TimeField(null=True, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    distance_meters = models.FloatField(null=True, blank=True, help_text="Calculated distance to kindergarten in meters")
    is_within_geofence = models.BooleanField(default=False)
    face_snapshot = models.ImageField(upload_to='face_attendance/', blank=True, null=True)
    status = models.CharField(max_length=25, choices=STATUS_CHOICES, default='VERIFIED')
    late_minutes = models.PositiveIntegerField(default=0, verbose_name="Kechikkan minutlar")
    penalty_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'), verbose_name="Shtraf foizi (%)")
    penalty_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Ushlab qolingan summa (UZS)")
    is_late = models.BooleanField(default=False, verbose_name="Kechikkanmi")
    early_leave_minutes = models.PositiveIntegerField(default=0, verbose_name="Barvaqt ketgan minutlar")
    early_leave_penalty_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Barvaqt ketish shtrafi (UZS)")
    is_early_leave = models.BooleanField(default=False, verbose_name="Barvaqt ketganmi")
    notes = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at']

    @property
    def total_penalty_for_day(self):
        """Kechikish va barvaqt ketish shtraflari yig'indisi"""
        return (self.penalty_amount or Decimal('0.00')) + (self.early_leave_penalty_amount or Decimal('0.00'))

    def check_and_calculate_early_leave(self):
        """
        Agar xodimning check_out_time vaqti kiritilgan bo'lsa va rasmiy ish tugash vaqtidan
        oldin chiqib ketgan bo'lsa, 'early_leave' sifatida aniqlaydi va jarima hisoblaydi.
        """
        if not self.check_out_time or not self.teacher:
            return 0, Decimal('0.00'), Decimal('0.00'), 0

        # Dam olish kuni bo'lsa shtraf belgilanmaydi
        if hasattr(self.teacher, 'is_working_day') and not self.teacher.is_working_day(self.date):
            self.is_early_leave = False
            self.early_leave_minutes = 0
            self.early_leave_penalty_amount = Decimal('0.00')
            return 0, Decimal('0.00'), Decimal('0.00'), 0

        from .audit_utils import calculate_early_leave_penalty
        early_mins, pen_pct, pen_amt, tier = calculate_early_leave_penalty(
            self.check_out_time,
            work_end_time=getattr(self.teacher, 'work_end_time', None),
            salary=getattr(self.teacher, 'salary', Decimal('0.00')),
            staff_user=self.teacher,
            check_date=self.date
        )

        if early_mins > 0:
            self.is_early_leave = True
            self.early_leave_minutes = early_mins
            self.early_leave_penalty_amount = pen_amt
        else:
            self.is_early_leave = False
            self.early_leave_minutes = 0
            self.early_leave_penalty_amount = Decimal('0.00')

        return early_mins, pen_pct, pen_amt, tier

    def save(self, *args, **kwargs):
        # Agar check_out_time bor bo'lsa va erta ketish ko'rsatkichi hisoblanmagan bo'lsa
        if self.check_out_time and not self.early_leave_minutes and not self.is_early_leave:
            self.check_and_calculate_early_leave()
        super().save(*args, **kwargs)

        # Erta ketish jarimasi mavjud bo'lsa StaffBonusPenalty jadvali va oylik maoshni sinxronlash
        if self.is_early_leave and self.early_leave_penalty_amount > 0 and self.teacher:
            try:
                from django.apps import apps
                BonusPenaltyModel = apps.get_model('kindergarten', 'StaffBonusPenalty')
                from .audit_utils import sync_staff_monthly_salary
                BonusPenaltyModel.objects.update_or_create(
                    staff=self.teacher,
                    date=self.date,
                    record_type='PENALTY_EARLY_LEAVE',
                    defaults={
                        'late_minutes': self.early_leave_minutes,
                        'percentage': getattr(self.teacher, 'penalty_rate_tier1', Decimal('10.00')),
                        'amount': self.early_leave_penalty_amount,
                        'description': (
                            f"Ishdan barvaqt ketish: {self.check_out_time.strftime('%H:%M:%S') if self.check_out_time else ''}. "
                            f"{self.early_leave_minutes} minut erta ketdi (-{self.early_leave_penalty_amount:,.0f} UZS)."
                        ),
                        'staff_attendance': self,
                    }
                )
                sync_staff_monthly_salary(self.teacher, self.date.month, self.date.year)
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning("Error syncing early leave penalty: %s", e)

    def __str__(self):
        return f"{self.teacher.get_full_name() or self.teacher.username} [{self.date}] - {self.get_status_display()} ({self.distance_meters}m)"


class MonthlyInvoice(models.Model):
    STATUS_CHOICES = (
        ('UNPAID', 'Unpaid (To‘lanmagan / Qarzdor)'),
        ('PARTIAL', 'Partially Paid (Qisman to‘langan)'),
        ('PAID', 'Fully Paid (To‘langan)'),
    )
    child = models.ForeignKey(Child, on_delete=models.CASCADE, related_name='invoices')
    month = models.PositiveSmallIntegerField(help_text="1 to 12")
    year = models.PositiveIntegerField(default=2026)
    base_fee = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal('2500000.00'))
    discount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal('0.00'), help_text="Chegirma (skidka) summasi")
    meal_rate = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal('25000.00'))
    excused_days_count = models.PositiveIntegerField(default=0, help_text="Excused absences from previous month")
    recalculation_amount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal('0.00'), help_text="excused_days * meal_rate deducted")
    total_amount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal('2500000.00'))
    paid_amount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal('0.00'))
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='UNPAID')
    due_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('child', 'month', 'year')
        ordering = ['-year', '-month', 'child__first_name']

    @property
    def remaining_debt(self):
        if self.child and getattr(self.child, 'is_mahalla', False):
            return Decimal('0.00')
        debt = self.total_amount - self.paid_amount
        return max(Decimal('0.00'), debt)

    def calculate_totals(self):
        if self.child and getattr(self.child, 'is_mahalla', False):
            self.total_amount = Decimal('0.00')
            self.status = 'PAID'
            return
        self.recalculation_amount = Decimal(self.excused_days_count) * self.meal_rate
        self.total_amount = max(Decimal('0.00'), self.base_fee - self.discount - self.recalculation_amount)
        if self.total_amount == Decimal('0.00'):
            self.status = 'PAID'
        elif self.paid_amount >= self.total_amount:
            self.status = 'PAID'
        elif self.paid_amount > Decimal('0.00'):
            self.status = 'PARTIAL'
        else:
            self.status = 'UNPAID'

    def save(self, *args, **kwargs):
        self.calculate_totals()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Invoice {self.month}/{self.year} - {self.child.full_name} ({self.get_status_display()})"


class Payment(models.Model):
    PAYMENT_METHODS = (
        ('CARD', 'Karta (Uzcard / Humo)'),
        ('TERMINAL', 'Terminal'),
        ('CLICK_PAYME', 'Payme / Click'),
        ('CASH', 'Naqd pul'),
        ('MARTA', 'Marta orqali'),
        ('BANK_TRANSFER', 'Bank o‘tkazmasi'),
        ('ANNUAL', 'Yillik to‘lov'),
    )
    invoice = models.ForeignKey(MonthlyInvoice, on_delete=models.CASCADE, related_name='payments', null=True, blank=True)
    temporary_child = models.ForeignKey('TemporaryChild', on_delete=models.SET_NULL, null=True, blank=True, related_name='payments', verbose_name="Vaqtinchalik bola")
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS, default='CARD')
    duration_months = models.PositiveIntegerField(default=1, verbose_name="To'lov qamrab olgan oylar soni")
    transaction_id = models.CharField(max_length=100, blank=True, null=True, verbose_name="Chek / Kvitansiya raqami")
    paid_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    reason = models.TextField(blank=True, null=True, verbose_name="To'lov sababi / Chegirma izohi")
    notes = models.CharField(max_length=255, blank=True, null=True, verbose_name="Qo'shimcha izoh")

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.invoice:
            total_paid = sum(p.amount for p in self.invoice.payments.all())
            self.invoice.paid_amount = total_paid
            self.invoice.save()
        if self.temporary_child:
            total_paid = sum(p.amount for p in self.temporary_child.payments.all())
            self.temporary_child.paid_amount = total_paid
            self.temporary_child.save()

    def delete(self, *args, **kwargs):
        inv = self.invoice
        temp_ch = self.temporary_child
        super().delete(*args, **kwargs)
        if inv:
            inv.paid_amount = sum(p.amount for p in inv.payments.all())
            inv.save()
        if temp_ch:
            temp_ch.paid_amount = sum(p.amount for p in temp_ch.payments.all())
            temp_ch.save()

    def __str__(self):
        target = self.invoice.child.full_name if self.invoice else (self.temporary_child.full_name if self.temporary_child else "Noma'lum")
        return f"Payment {self.amount} UZS for {target} ({self.get_payment_method_display()}) on {self.paid_at.strftime('%Y-%m-%d')}"


class ChatMessage(models.Model):
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sent_messages')
    recipient = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='received_messages')
    room_name = models.CharField(max_length=60, default='general', help_text="e.g. general, group_1, direct_1_2")
    message = models.TextField()
    attachment = models.FileField(upload_to='chat_attachments/', blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"[{self.room_name}] {self.sender.username}: {self.message[:30]}"


class StaffBonusPenalty(models.Model):
    TYPE_CHOICES = (
        ('PENALTY_LATE', 'Kechikish jarimasi (Shtraf)'),
        ('PENALTY_EARLY_LEAVE', 'Barvaqt ketish jarimasi (Shtraf)'),
        ('BONUS_EARLY', 'Erta kelish bonusi'),
        ('BONUS_PERFORMANCE', 'Faollik / Maxsus bonus'),
        ('OTHER_DEDUCTION', 'Boshqa ushlab qolish'),
    )
    staff = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bonus_penalties', verbose_name="Xodim")
    date = models.DateField(default=timezone.now, verbose_name="Sana")
    record_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='PENALTY_LATE', verbose_name="Turi")
    late_minutes = models.PositiveIntegerField(default=0, verbose_name="Kechikkan minutlar")
    percentage = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'), verbose_name="Foiz (%)")
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Summa (UZS)")
    description = models.CharField(max_length=255, blank=True, null=True, verbose_name="Izoh / Sabab")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='awarded_bonus_penalties', verbose_name="Tayinlagan shaxs")
    created_at = models.DateTimeField(auto_now_add=True)
    staff_attendance = models.ForeignKey(StaffAttendance, on_delete=models.SET_NULL, null=True, blank=True, related_name='penalty_records')

    class Meta:
        ordering = ['-date', '-created_at']
        verbose_name = "Xodim Bonusi / Shtrafi"
        verbose_name_plural = "Xodimlar Bonuslari va Shtraflari"

    def __str__(self):
        return f"{self.staff.get_full_name() or self.staff.username} - {self.get_record_type_display()}: {self.amount:,.0f} UZS"


class StaffMonthlySalary(models.Model):
    STATUS_CHOICES = (
        ('PENDING', 'Kutilmoqda / 10-sanagacha'),
        ('PAID', 'To‘langan'),
    )
    staff = models.ForeignKey(User, on_delete=models.CASCADE, related_name='monthly_salaries', verbose_name="Xodim")
    month = models.PositiveSmallIntegerField(help_text="1 dan 12 gacha")
    year = models.PositiveIntegerField(default=2026)
    base_salary = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Asosiy Maosh")
    total_penalties = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Barcha Shtraflar")
    raw_penalties = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Haqiqiy hisoblangan shtraflar (limitgacha)")
    is_penalty_capped = models.BooleanField(default=False, verbose_name="Maksimal limit qo'llanganmi")
    total_bonuses = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Barcha Bonuslar")
    net_salary = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="Yakuniy Oylik Maosh")
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='PENDING', verbose_name="Holati")
    paid_at = models.DateTimeField(null=True, blank=True, verbose_name="To'langan vaqti")
    notes = models.TextField(blank=True, null=True, verbose_name="Izoh")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('staff', 'month', 'year')
        ordering = ['-year', '-month', 'staff__first_name']
        verbose_name = "Oylik Maosh Dökümi"
        verbose_name_plural = "Oylik Maosh Dökümlari"

    def calculate_net(self):
        # Formula: Yakuniy Oylik = Asosiy Maosh - (Barcha Shtraflar) + (Bonuslar)
        self.net_salary = max(Decimal('0.00'), self.base_salary - self.total_penalties + self.total_bonuses)

    def save(self, *args, **kwargs):
        self.calculate_net()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.staff.get_full_name() or self.staff.username} - {self.month}/{self.year}: {self.net_salary:,.0f} UZS"


class TemporaryChild(models.Model):
    """Sinov muddatida (vaqtinchalik) kelgan bolalar"""
    TRIAL_STATUS = (
        ('ACTIVE', 'Sinov jarayonida'),
        ('PROMOTED', 'Doimiy guruhga o\'tkazildi'),
        ('LEFT', 'Ketib qoldi'),
    )
    first_name = models.CharField(max_length=60, verbose_name="Ismi")
    last_name = models.CharField(max_length=60, verbose_name="Familiyasi")
    parent_full_name = models.CharField(max_length=120, blank=True, null=True, verbose_name="Ota-onasi F.I.SH")
    parent_phone = models.CharField(max_length=25, verbose_name="Ota-ona telefoni")
    birth_date = models.DateField(blank=True, null=True, verbose_name="Tug'ilgan sanasi")
    gender = models.CharField(max_length=1, choices=Child.GENDER_CHOICES, default='M', verbose_name="Jinsi")
    start_date = models.DateField(default=timezone.now, verbose_name="Kelgan sanasi")
    trial_days = models.PositiveIntegerField(default=3, verbose_name="Sinov kunlari soni")
    daily_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('100000.00'), verbose_name="Kunlik badal (UZS)")
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), verbose_name="To'langan summa")
    status = models.CharField(max_length=15, choices=TRIAL_STATUS, default='ACTIVE', verbose_name="Holati")
    target_group = models.ForeignKey('Group', on_delete=models.SET_NULL, null=True, blank=True, related_name='trial_children', verbose_name="Mo'ljaldagi guruh")
    promoted_child = models.OneToOneField('Child', on_delete=models.SET_NULL, null=True, blank=True, related_name='trial_record', verbose_name="O'tkazilgan bola")
    promoted_at = models.DateTimeField(null=True, blank=True, verbose_name="O'tkazilgan sana")
    notes = models.TextField(blank=True, null=True, verbose_name="Izoh")
    registered_by = models.ForeignKey('User', on_delete=models.SET_NULL, null=True, blank=True, related_name='registered_trial_children', verbose_name="Qayd etgan xodim")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Vaqtinchalik Bola (Sinov)"
        verbose_name_plural = "Vaqtinchalik Bolalar (Sinov)"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def end_date(self):
        from datetime import timedelta
        return self.start_date + timedelta(days=self.trial_days - 1)

    @property
    def total_fee(self):
        return Decimal(self.trial_days) * self.daily_fee

    @property
    def remaining_fee(self):
        return max(Decimal('0.00'), self.total_fee - self.paid_amount)

    @property
    def days_remaining(self):
        today = timezone.now().date()
        remaining = (self.end_date - today).days + 1
        return max(0, remaining)

    @property
    def is_expired(self):
        return timezone.now().date() > self.end_date

    def __str__(self):
        return f"{self.full_name} (Sinov: {self.trial_days} kun, {self.start_date})"


class AuditLog(models.Model):
    CATEGORY_CHOICES = (
        ('FACE_ID', 'Face ID Keldi-Ketdi'),
        ('CHILD_ATTENDANCE', 'Bolalar Davomati'),
        ('PENALTY', 'Ushlab qolingan Shtraf'),
        ('BONUS', 'Berilgan Bonus'),
        ('PAYMENT', 'Qabul qilingan To‘lov'),
        ('SYSTEM', 'Tizim Boshqaruvi'),
    )
    category = models.CharField(max_length=25, choices=CATEGORY_CHOICES, default='SYSTEM', verbose_name="Kategoriya")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_logs', verbose_name="Mas'ul / Xodim")
    action = models.CharField(max_length=150, verbose_name="Harakat")
    description = models.TextField(verbose_name="Tafsilotlar")
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name="IP Manzil")
    created_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Sana va Vaqt")

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Tizim Tarixi (Audit Log)"
        verbose_name_plural = "Tizim Tarixi (Audit Logs)"

    def __str__(self):
        return f"[{self.get_category_display()}] {self.action} - {self.created_at.strftime('%Y-%m-%d %H:%M:%S')}"


class Expense(models.Model):
    """Chiqimlar (Xarajatlar) modeli"""
    CATEGORY_CHOICES = (
        ('ADVANCE', 'Avans (Xodimlar)'),
        ('FOOD', 'Oziq-ovqat va Ovqat'),
        ('UTILITY', 'Kommunal xizmatlar (Elektr, Gaz, Suv)'),
        ('SALARY', 'Maosh to\'lovi'),
        ('MATERIAL', 'Xo\'jalik mollari va Jihozlar'),
        ('REPAIR', 'Ta\'mirlash va Xizmat ko\'rsatish'),
        ('OTHER', 'Boshqa chiqimlar'),
    )
    PAYMENT_METHODS = (
        ('CASH', 'Naqd pul'),
        ('CARD', 'Karta / Bank'),
        ('OTHER', 'Boshqa'),
    )
    title = models.CharField(max_length=200, verbose_name="Nomi / Sababi")
    amount = models.DecimalField(max_digits=14, decimal_places=2, verbose_name="Summasi (UZS)")
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='OTHER', verbose_name="Kategoriya")
    payment_method = models.CharField(max_length=10, choices=PAYMENT_METHODS, default='CASH', verbose_name="To'lov usuli")
    date = models.DateField(default=timezone.now, verbose_name="Sana")
    description = models.TextField(blank=True, null=True, verbose_name="Izoh / Qo'shimcha ma'lumot")
    receipt_number = models.CharField(max_length=100, blank=True, null=True, verbose_name="Chek / Hujjat raqami")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses', verbose_name="Kiritgan xodim")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-created_at']
        verbose_name = "Chiqim (Xarajat)"
        verbose_name_plural = "Chiqimlar (Xarajatlar)"

    def __str__(self):
        return f"[{self.get_category_display()}] {self.title}: {self.amount:,.0f} UZS ({self.date})"


class AdmissionLead(models.Model):
    """
    Qabul (CRM) va Lidlar Modeli:
    Ota-onalar murojaati, marketing manbalari, qayta qo'ng'iroq va tashrif monitoringi.
    """
    MARKETING_CHANNELS = (
        ('TELEGRAM', 'Telegram'),
        ('INSTAGRAM', 'Instagram'),
        ('BANNER', 'Ko‘chadagi banner'),
        ('WORD_OF_MOUTH', 'Salafan marketing / Flayer'),
        ('OTHER', 'Boshqa'),
    )

    STATUS_CHOICES = (
        ('NEW', 'Yangi'),
        ('THINKING', 'O‘ylashmoqda'),
        ('VISITED', 'Qabulga keldi'),
        ('CONTRACTED', 'Shartnoma tuzildi'),
        ('REJECTED', 'Rad etildi'),
    )

    full_name = models.CharField(max_length=150, verbose_name="Ota-ona ismi (F.I.SH)")
    phone = models.CharField(max_length=30, verbose_name="Telefon raqami")
    child_name = models.CharField(max_length=120, blank=True, null=True, verbose_name="Farzandining ismi")
    child_age = models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="Farzandining yoshi")
    interested_direction = models.CharField(
        max_length=150,
        verbose_name="Qiziqqan yo'nalishi",
        help_text="Masalan: Standart bog'cha, Rus tili guruhi, Ingliz tili / Mental arifmetika, Sport / Gimnastika"
    )
    marketing_channel = models.CharField(
        max_length=30,
        choices=MARKETING_CHANNELS,
        default='TELEGRAM',
        verbose_name="Marketing kanali"
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='NEW',
        verbose_name="Holati (Status)"
    )
    is_contract_signed = models.BooleanField(
        default=False,
        verbose_name="Shartnoma tuzilganmi"
    )
    manager = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='leads',
        verbose_name="Biriktirilgan Menejer"
    )
    next_call_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Qayta qo'ng'iroq qilish sanasi"
    )
    visit_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Qabulga kelish sanasi va vaqti"
    )
    notes = models.TextField(
        blank=True,
        null=True,
        verbose_name="Muloqot xulosasi va izohlar"
    )
    converted_child = models.ForeignKey(
        'Child',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='lead_origin',
        verbose_name="Qabul qilingan bola"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Kiritilgan sana")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="So'nggi tahrir")

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Qabul Lidi (CRM)"
        verbose_name_plural = "Qabul Lidlar (CRM)"

    def __str__(self):
        return f"{self.full_name} ({self.phone}) - {self.get_status_display()}"

    def save(self, *args, **kwargs):
        # Agar status Shartnoma tuzildi bo'lsa, avtomatik is_contract_signed=True
        if self.status == 'CONTRACTED':
            self.is_contract_signed = True
        elif self.is_contract_signed and self.status not in ['CONTRACTED', 'REJECTED']:
            self.status = 'CONTRACTED'
        super().save(*args, **kwargs)

    @property
    def is_visit_today(self):
        """Bugun qabulga kelishi rejalashtirilganmi"""
        if not self.visit_date:
            return False
        return timezone.localtime(self.visit_date).date() == timezone.localtime(timezone.now()).date()

    @property
    def is_call_today(self):
        """Bugun qayta qo'ng'iroq qilish kerakmi"""
        if not self.next_call_date:
            return False
        return self.next_call_date == timezone.localtime(timezone.now()).date()

    @property
    def is_call_overdue(self):
        """Qayta qo'ng'iroq muddati o'tib ketganmi"""
        if not self.next_call_date or self.status in ['CONTRACTED', 'REJECTED']:
            return False
        return self.next_call_date < timezone.localtime(timezone.now()).date()


class StaffDocument(models.Model):
    """
    Xodimlar hujjatlari: Pasport nusxasi, diplom, tibbiy daftarcha, mehnat shartnomasi va hk.
    """
    DOC_TYPES = (
        ('PASSPORT', 'Pasport nusxasi'),
        ('DIPLOMA', 'Diplom / Ma\'lumoti haqida hujjat'),
        ('MEDICAL', 'Tibbiy daftarcha (Sanitariya)'),
        ('CONTRACT', 'Mehnat shartnomasi / Buyruq'),
        ('CERTIFICATE', 'Sertifikat / Malaka oshirish'),
        ('OTHER', 'Boshqa hujjat'),
    )

    staff = models.ForeignKey(User, on_delete=models.CASCADE, related_name='documents', verbose_name="Xodim")
    title = models.CharField(max_length=200, verbose_name="Hujjat nomi")
    document_type = models.CharField(max_length=20, choices=DOC_TYPES, default='OTHER', verbose_name="Hujjat turi")
    file = models.FileField(upload_to='staff_documents/', verbose_name="Fayl")
    expiry_date = models.DateField(null=True, blank=True, verbose_name="Amal qilish muddati (agar bo'lsa)")
    notes = models.TextField(blank=True, null=True, verbose_name="Qo'shimcha izoh")
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='uploaded_docs')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']
        verbose_name = "Xodim Hujjati"
        verbose_name_plural = "Xodimlar Hujjatlari"

    def __str__(self):
        return f"{self.staff.get_full_name() or self.staff.username} - {self.title}"

    @property
    def is_expired(self):
        """Muddati o'tganmi (masalan, tibbiy daftarcha)"""
        if not self.expiry_date:
            return False
        return self.expiry_date < timezone.localtime(timezone.now()).date()


class StaffRating(models.Model):
    """
    Xodimlar faoliyati reytingi va baholash tizimi:
    Direktor yoki Menejer tomonidan xodimlarga qo'yiladigan ballar va izohlar.
    """
    CRITERIA_CHOICES = (
        ('PEDAGOGY', 'Pedagogik mahorat va dars sifati'),
        ('DISCIPLINE', 'Intizom, davomat va aniqlik'),
        ('PARENT_RELATIONS', 'Ota-onalar bilan muomala va aloqa'),
        ('HYGIENE', 'Guruh tozaligi va gigiyena'),
        ('INITIATIVE', 'Tashabbuskorlik va fidoyilik'),
        ('GENERAL', 'Umumiy oylik baholash'),
    )

    staff = models.ForeignKey(User, on_delete=models.CASCADE, related_name='ratings', verbose_name="Baholangan xodim")
    rated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='given_ratings', verbose_name="Baholagan rahbar")
    score = models.PositiveSmallIntegerField(
        default=5,
        verbose_name="Baho (1 dan 5 gacha)",
        help_text="1 - Qoniqarsiz, 2 - O'rtacha, 3 - Yaxshi, 4 - A'lo, 5 - Namunali"
    )
    criteria = models.CharField(max_length=30, choices=CRITERIA_CHOICES, default='GENERAL', verbose_name="Baholash mezoni")
    date = models.DateField(default=timezone.now, verbose_name="Sana")
    comment = models.TextField(blank=True, null=True, verbose_name="Fikr-mulohaza / Izoh")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at']
        verbose_name = "Xodim Reytingi"
        verbose_name_plural = "Xodimlar Reytinglari"

    def __str__(self):
        return f"{self.staff.get_full_name() or self.staff.username} - {self.score} ball ({self.get_criteria_display()})"


class SMSLog(models.Model):
    """
    Eskiz.uz orqali yuborilgan SMS xabarlar jurnali (log):
    Har bir ommaviy yoki yakka SMS natijasi, xatolik sababi va qabul qiluvchi ma'lumotlarini saqlaydi.
    """
    STATUS_CHOICES = (
        ('SENT', 'Yuborildi'),
        ('FAILED', 'Xatolik'),
        ('SKIPPED', "O'tkazib yuborildi"),
    )

    phone = models.CharField(max_length=25, db_index=True, verbose_name="Telefon raqam")
    parent_name = models.CharField(max_length=150, blank=True, null=True, verbose_name="Ota-ona F.I.SH")
    child_names = models.CharField(max_length=300, blank=True, null=True, verbose_name="Bolalar")
    children = models.ManyToManyField(Child, blank=True, related_name='sms_logs', verbose_name="Bolalar")
    month = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Hisob oyi")
    year = models.PositiveIntegerField(null=True, blank=True, verbose_name="Hisob yili")
    debt_amount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal('0.00'), verbose_name="Qarzdorlik summasi (UZS)")
    message = models.TextField(verbose_name="SMS matni")
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='SENT', db_index=True, verbose_name="Holati")
    provider_message_id = models.CharField(max_length=100, blank=True, null=True, verbose_name="Eskiz SMS ID")
    error_message = models.TextField(blank=True, null=True, verbose_name="Xatolik sababi")
    response_data = models.JSONField(blank=True, null=True, verbose_name="API javobi")
    sent_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sent_sms_logs',
        verbose_name="Yuborgan xodim"
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Yuborilgan vaqti")

    class Meta:
        ordering = ['-created_at']
        verbose_name = "SMS Yuborish Logi"
        verbose_name_plural = "SMS Yuborish Loglari"

    def __str__(self):
        return f"[{self.get_status_display()}] {self.phone} ({self.child_names or '-'}) - {self.created_at.strftime('%Y-%m-%d %H:%M')}"




