from django.urls import path

from . import web_views

app_name = 'mobile_portal'

urlpatterns = [
    path('', web_views.mobile_hub_view, name='hub'),
    path('daily-reports/', web_views.mobile_daily_reports_view, name='daily_reports'),
    path('food-menu/', web_views.mobile_food_menu_view, name='food_menu'),
    path('activities/', web_views.mobile_activities_view, name='activities'),
    path('moments/', web_views.mobile_moments_view, name='moments'),
    path('notifications/', web_views.mobile_notifications_view, name='notifications'),
    path('parent-chat/', web_views.mobile_parent_chat_view, name='parent_chat'),
    path('users-sms/', web_views.mobile_users_sms_view, name='users_sms'),
]
