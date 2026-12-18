from django.contrib import admin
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


@admin.register(PhoneOTP)
class PhoneOTPAdmin(admin.ModelAdmin):
    list_display = ('phone', 'is_used', 'attempts', 'expires_at', 'created_at')
    list_filter = ('is_used', 'created_at')
    search_fields = ('phone',)
    readonly_fields = ('code_hash', 'created_at')


@admin.register(UserMobileProfile)
class UserMobileProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'mobile_role', 'has_pin', 'biometric_enabled', 'device_platform', 'updated_at')
    list_filter = ('mobile_role', 'biometric_enabled', 'device_platform')
    search_fields = ('user__username', 'user__first_name', 'user__phone_number')
    readonly_fields = ('pin_hash', 'updated_at')


@admin.register(ParentPaymentCard)
class ParentPaymentCardAdmin(admin.ModelAdmin):
    list_display = ('user', 'card_type', 'masked_number', 'card_holder', 'expire_date', 'is_default', 'created_at')
    list_filter = ('card_type', 'is_default')
    search_fields = ('user__username', 'card_holder', 'last4')


@admin.register(ChildDailyReport)
class ChildDailyReportAdmin(admin.ModelAdmin):
    list_display = ('child', 'date', 'mood', 'sleep_duration', 'meals_score', 'activities_completed', 'updated_at')
    list_filter = ('date', 'mood')
    search_fields = ('child__first_name', 'child__last_name', 'teacher_comment')


@admin.register(DailyFoodMenu)
class DailyFoodMenuAdmin(admin.ModelAdmin):
    list_display = ('date', 'group', 'meal_type', 'time', 'title', 'calories', 'is_completed')
    list_filter = ('date', 'group', 'is_completed')
    search_fields = ('title', 'meal_type', 'description')


@admin.register(DailyActivity)
class DailyActivityAdmin(admin.ModelAdmin):
    list_display = ('date', 'group', 'time', 'title', 'teacher_name', 'status')
    list_filter = ('date', 'group', 'status')
    search_fields = ('title', 'teacher_name')


@admin.register(ChildMoment)
class ChildMomentAdmin(admin.ModelAdmin):
    list_display = ('title', 'child', 'group', 'taken_at', 'uploaded_by')
    list_filter = ('group', 'taken_at')
    search_fields = ('title', 'caption', 'child__first_name')


@admin.register(MobileNotification)
class MobileNotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'notification_type', 'title', 'is_unread', 'is_task_done', 'created_at')
    list_filter = ('notification_type', 'is_unread', 'created_at')
    search_fields = ('user__username', 'title', 'description')


@admin.register(PaymentGatewayTransaction)
class PaymentGatewayTransactionAdmin(admin.ModelAdmin):
    list_display = ('provider', 'provider_tx_id', 'invoice', 'amount', 'status', 'created_at')
    list_filter = ('provider', 'status', 'created_at')
    search_fields = ('provider_tx_id', 'invoice__child__first_name')

