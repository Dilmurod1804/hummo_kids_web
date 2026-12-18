from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone


class PhoneOTP(models.Model):
    """
    Mobil ilova orqali telefon raqami + SMS OTP kod bilan kirish uchun vaqtinchalik kodlar jadvali.
    """
    phone = models.CharField(max_length=20, db_index=True, verbose_name="Normalizatsiya qilingan telefon (998...)")
    code_hash = models.CharField(max_length=128, verbose_name="OTP kod xeshi")
    expires_at = models.DateTimeField(db_index=True, verbose_name="Amal qilish muddati")
    attempts = models.PositiveSmallIntegerField(default=0, verbose_name="Urinishlar soni")
    is_used = models.BooleanField(default=False, db_index=True, verbose_name="Ishlatilganmi")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "SMS OTP Kod"
        verbose_name_plural = "SMS OTP Kodlar"

    def set_code(self, raw_code: str) -> None:
        self.code_hash = make_password(str(raw_code))

    def verify_code(self, raw_code: str) -> bool:
        return check_password(str(raw_code), self.code_hash)

    @property
    def is_expired(self) -> bool:
        return timezone.now() > self.expires_at

    def __str__(self):
        return f"OTP({self.phone}, used={self.is_used})"


class UserMobileProfile(models.Model):
    """
    Mavjud `kindergarten.User` modeliga tegmasdan mobil ilova uchun PIN-kod,
    Face ID / biometrika, push-token va mobil rol ma'lumotlarini saqlaydi.
    """
    MOBILE_ROLE_CHOICES = (
        ('parent', 'Ota-ona'),
        ('teacher', 'Tarbiyachi'),
        ('admin', 'Administrator / Direktor'),
    )
    PLATFORM_CHOICES = (
        ('android', 'Android'),
        ('ios', 'iOS'),
        ('web', 'Web'),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='mobile_profile',
        verbose_name="Foydalanuvchi",
    )
    mobile_role = models.CharField(
        max_length=20,
        choices=MOBILE_ROLE_CHOICES,
        default='parent',
        verbose_name="Mobil ilova roli",
    )
    pin_hash = models.CharField(max_length=128, blank=True, null=True, verbose_name="PIN-kod xeshi")
    pin_failed_attempts = models.PositiveSmallIntegerField(default=0, verbose_name="Noto'g'ri PIN urinishlari")
    pin_locked_until = models.DateTimeField(blank=True, null=True, verbose_name="PIN bloklangan muddat")
    biometric_enabled = models.BooleanField(default=False, verbose_name="Face ID / Biometrika yoqilganmi")
    push_token = models.CharField(max_length=512, blank=True, null=True, verbose_name="FCM / APNs Push Token")
    device_platform = models.CharField(max_length=20, choices=PLATFORM_CHOICES, blank=True, null=True, verbose_name="Qurilma platformasi")
    language = models.CharField(max_length=10, default='uz', verbose_name="Ilova tili")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mobil Profil va Xavfsizlik"
        verbose_name_plural = "Mobil Profillar va Xavfsizlik"

    @property
    def has_pin(self) -> bool:
        return bool(self.pin_hash)

    @property
    def is_pin_locked(self) -> bool:
        return bool(self.pin_locked_until and timezone.now() < self.pin_locked_until)

    def set_pin(self, raw_pin: str) -> None:
        self.pin_hash = make_password(str(raw_pin))
        self.pin_failed_attempts = 0
        self.pin_locked_until = None

    def verify_pin(self, raw_pin: str) -> bool:
        if not self.pin_hash:
            return False
        if check_password(str(raw_pin), self.pin_hash):
            self.pin_failed_attempts = 0
            self.pin_locked_until = None
            self.save(update_fields=['pin_failed_attempts', 'pin_locked_until', 'updated_at'])
            return True
        self.pin_failed_attempts += 1
        if self.pin_failed_attempts >= 5:
            self.pin_locked_until = timezone.now() + timedelta(minutes=5)
        self.save(update_fields=['pin_failed_attempts', 'pin_locked_until', 'updated_at'])
        return False

    def __str__(self):
        return f"MobileProfile({self.user.username}, role={self.mobile_role})"


class ParentPaymentCard(models.Model):
    """
    Ota-onalarning mobil ilovada bog'langan (faqat maskalangan) to'lov kartalari.
    To'liq karta raqami va CVV hech qachon saqlanmaydi.
    """
    CARD_TYPES = (
        ('humo', 'Humo'),
        ('uzcard', 'Uzcard'),
        ('visa', 'Visa'),
        ('mastercard', 'Mastercard'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='payment_cards',
        verbose_name="Foydalanuvchi",
    )
    masked_number = models.CharField(max_length=32, verbose_name="Maskalangan raqam")
    last4 = models.CharField(max_length=4, verbose_name="Oxirgi 4 raqam")
    card_holder = models.CharField(max_length=120, verbose_name="Karta egasi")
    expire_date = models.CharField(max_length=10, verbose_name="Amal qilish muddati (MM/YY)")
    card_type = models.CharField(max_length=20, choices=CARD_TYPES, default='humo', verbose_name="Karta turi")
    is_default = models.BooleanField(default=False, verbose_name="Asosiy kartami")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_default', '-created_at']
        verbose_name = "Saqlangan Karta"
        verbose_name_plural = "Saqlangan Kartalar"

    def __str__(self):
        return f"{self.card_type.upper()} {self.masked_number} ({self.user.username})"


class ChildDailyReport(models.Model):
    """
    Farzandning kunlik hisoboti (kayfiyat, uyqu, ovqatlanish, mashg'ulotlar va tarbiyachi izohi).
    """
    child = models.ForeignKey(
        'kindergarten.Child',
        on_delete=models.CASCADE,
        related_name='daily_reports',
        verbose_name="Bola",
    )
    date = models.DateField(default=timezone.localdate, db_index=True, verbose_name="Sana")
    mood = models.CharField(max_length=40, default="A'lo", verbose_name="Kayfiyat")
    sleep_duration = models.CharField(max_length=50, default="2 soat", verbose_name="Uyqu davomiyligi")
    meals_score = models.CharField(max_length=30, default="100%", verbose_name="Ovqatlanish ko'rsatkichi")
    activities_completed = models.CharField(max_length=60, default="4 ta", verbose_name="Bajarilgan mashg'ulotlar")
    teacher_comment = models.TextField(blank=True, null=True, verbose_name="Tarbiyachi izohi")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_daily_reports',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('child', 'date')
        ordering = ['-date']
        verbose_name = "Kunlik Bola Hisoboti"
        verbose_name_plural = "Kunlik Bola Hisobotlari"

    def __str__(self):
        return f"{self.child.full_name} ({self.date}) - {self.mood}"


class DailyFoodMenu(models.Model):
    """Kunlik ovqatlanish taomnomasi (barcha guruhlar yoki muayyan guruh uchun)."""
    date = models.DateField(default=timezone.localdate, db_index=True, verbose_name="Sana")
    group = models.ForeignKey(
        'kindergarten.Group',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='food_menus',
        verbose_name="Guruh (bo'sh bo'lsa barchaga)",
    )
    meal_type = models.CharField(max_length=60, verbose_name="Taom vaqti (Nonushta, Tushlik...)")
    time = models.CharField(max_length=20, verbose_name="Vaqti (08:30)")
    title = models.CharField(max_length=150, verbose_name="Taom nomi")
    description = models.TextField(blank=True, default='', verbose_name="Tarkibi / tavsif")
    calories = models.CharField(max_length=40, blank=True, default='', verbose_name="Kaloriya")
    is_completed = models.BooleanField(default=True, verbose_name="Berildimi")
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['date', 'sort_order', 'time']
        verbose_name = "Kunlik Taomnoma"
        verbose_name_plural = "Kunlik Taomnomalar"

    def __str__(self):
        return f"{self.date} | {self.meal_type}: {self.title}"


class DailyActivity(models.Model):
    """Kunlik mashg'ulotlar jadvali."""
    STATUS_CHOICES = (
        ('completed', 'Yakunlangan'),
        ('ongoing', 'Davom etmoqda'),
        ('upcoming', 'Kutilmoqda'),
    )

    date = models.DateField(default=timezone.localdate, db_index=True, verbose_name="Sana")
    group = models.ForeignKey(
        'kindergarten.Group',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='daily_activities',
        verbose_name="Guruh (bo'sh bo'lsa barchaga)",
    )
    time = models.CharField(max_length=20, verbose_name="Vaqt (10:00)")
    title = models.CharField(max_length=150, verbose_name="Mashg'ulot nomi")
    description = models.TextField(blank=True, default='', verbose_name="Tavsif")
    teacher_name = models.CharField(max_length=120, blank=True, default='', verbose_name="Mas'ul tarbiyachi")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='upcoming')
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['date', 'sort_order', 'time']
        verbose_name = "Kunlik Mashg'ulot"
        verbose_name_plural = "Kunlik Mashg'ulotlar"

    def __str__(self):
        return f"{self.date} {self.time} - {self.title}"


class ChildMoment(models.Model):
    """Fotogalereya (Lahzalar) — farzand yoki guruh rasmlari."""
    child = models.ForeignKey(
        'kindergarten.Child',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='moments',
        verbose_name="Bola",
    )
    group = models.ForeignKey(
        'kindergarten.Group',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='moments',
        verbose_name="Guruh",
    )
    title = models.CharField(max_length=150, verbose_name="Sarlavha")
    caption = models.TextField(blank=True, default='', verbose_name="Izoh")
    image = models.ImageField(upload_to='child_moments/', blank=True, null=True, verbose_name="Rasm")
    taken_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Olingan vaqt")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_moments',
    )

    class Meta:
        ordering = ['-taken_at']
        verbose_name = "Bola Lahzasi (Galereya)"
        verbose_name_plural = "Bolalar Lahzalari (Galereya)"

    def __str__(self):
        return f"{self.title} ({self.taken_at.strftime('%Y-%m-%d')})"


class MobileNotification(models.Model):
    """Mobil ilova ichidagi bildirishnomalar (vazifa, to'lov, hisobot, salomatlik, tadbir)."""
    TYPE_CHOICES = (
        ('task', 'Topshiriq / Vazifa'),
        ('payment', "To'lov"),
        ('report', 'Kunlik hisobot'),
        ('health', 'Salomatlik'),
        ('event', "Tadbir / E'lon"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='mobile_notifications',
        verbose_name="Qabul qiluvchi",
    )
    child = models.ForeignKey(
        'kindergarten.Child',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='mobile_notifications',
    )
    title = models.CharField(max_length=200, verbose_name="Sarlavha")
    subtitle = models.CharField(max_length=200, blank=True, default='', verbose_name="Qisqa izoh")
    description = models.TextField(blank=True, default='', verbose_name="Batafsil matn")
    notification_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='event')
    action_label = models.CharField(max_length=80, blank=True, null=True, verbose_name="Tugma matni")
    is_unread = models.BooleanField(default=True, db_index=True, verbose_name="O'qilmaganmi")
    is_task_done = models.BooleanField(default=False, verbose_name="Vazifa bajarildimi")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Mobil Bildirishnoma"
        verbose_name_plural = "Mobil Bildirishnomalar"

    def __str__(self):
        return f"[{self.notification_type}] {self.title} -> {self.user.username}"


class PaymentGatewayTransaction(models.Model):
    """Payme / Click onlayn to'lov shlyuzlari tranzaksiyalari jurnali."""
    PROVIDER_CHOICES = (
        ('payme', 'Payme'),
        ('click', 'Click'),
    )
    STATUS_CHOICES = (
        ('CREATED', 'Yaratildi'),
        ('PERFORMED', 'Tasdiqlandi'),
        ('CANCELLED', 'Bekor qilindi'),
        ('FAILED', 'Xatolik'),
    )

    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES, db_index=True)
    provider_tx_id = models.CharField(max_length=120, db_index=True, verbose_name="Shlyuz tranzaksiya ID")
    invoice = models.ForeignKey(
        'kindergarten.MonthlyInvoice',
        on_delete=models.CASCADE,
        related_name='gateway_transactions',
        verbose_name="Invoys",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='gateway_transactions',
    )
    payment = models.ForeignKey(
        'kindergarten.Payment',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='gateway_transactions',
    )
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='CREATED', db_index=True)
    raw_payload = models.JSONField(blank=True, null=True)
    performed_at = models.DateTimeField(blank=True, null=True)
    cancelled_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('provider', 'provider_tx_id')
        ordering = ['-created_at']
        verbose_name = "Onlayn To'lov Tranzaksiyasi (Payme/Click)"
        verbose_name_plural = "Onlayn To'lov Tranzaksiyalari (Payme/Click)"

    def __str__(self):
        return f"{self.provider.upper()} #{self.provider_tx_id} ({self.status})"

