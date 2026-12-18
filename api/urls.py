from django.urls import re_path

from . import views

app_name = 'api'

urlpatterns = [
    # ─── 1. AUTH & SECURITY (Ilovadagi Login, OTP, PIN, Profil) ───────────────
    re_path(r'^auth/send-otp/?$', views.SendOTPView.as_view(), name='auth_send_otp'),
    re_path(r'^auth/verify-otp/?$', views.VerifyOTPView.as_view(), name='auth_verify_otp'),
    re_path(r'^auth/login/?$', views.StaffLoginView.as_view(), name='auth_staff_login'),
    re_path(r'^auth/refresh-token/?$', views.RefreshTokenAPIView.as_view(), name='auth_refresh_token'),
    re_path(r'^auth/set-pin/?$', views.SetPinView.as_view(), name='auth_set_pin'),
    re_path(r'^auth/verify-pin/?$', views.VerifyPinView.as_view(), name='auth_verify_pin'),
    re_path(r'^auth/logout/?$', views.LogoutAPIView.as_view(), name='auth_logout'),
    re_path(r'^auth/me/?$', views.CurrentUserProfileView.as_view(), name='auth_me'),
    re_path(r'^auth/profile/update/?$', views.CurrentUserProfileView.as_view(), name='auth_profile_update'),

    # ─── 2. FARZANDLAR VA KUNLIK HISOBOTLAR (Home, Report, Menu, Activities, Moments)
    re_path(r'^children/?$', views.ChildrenListView.as_view(), name='children_list'),
    re_path(r'^children/(?P<child_id>\d+)/?$', views.ChildDetailView.as_view(), name='child_detail'),
    re_path(r'^children/(?P<child_id>\d+)/daily-report/?$', views.ChildDailyReportView.as_view(), name='child_daily_report'),
    re_path(r'^children/(?P<child_id>\d+)/activities/?$', views.ChildActivitiesView.as_view(), name='child_activities'),
    re_path(r'^children/(?P<child_id>\d+)/food-menu/?$', views.ChildFoodMenuView.as_view(), name='child_food_menu'),
    re_path(r'^children/(?P<child_id>\d+)/moments/?$', views.ChildMomentsView.as_view(), name='child_moments'),

    # ─── 3. TO'LOVLAR, KARTALAR VA KVITANSIYALAR ──────────────────────────────
    re_path(r'^payments/invoices/?$', views.InvoicesListView.as_view(), name='payments_invoices'),
    re_path(r'^payments/cards/?$', views.CardsListView.as_view(), name='payments_cards'),
    re_path(r'^payments/cards/add/?$', views.AddCardView.as_view(), name='payments_cards_add'),
    re_path(r'^payments/cards/(?P<card_id>\d+)/?$', views.DeleteCardView.as_view(), name='payments_cards_delete'),
    re_path(r'^payments/pay/?$', views.MakePaymentView.as_view(), name='payments_pay'),
    re_path(r'^payments/receipts/(?P<receipt_id>\d+)/?$', views.PaymentReceiptDetailView.as_view(), name='payments_receipt_detail'),

    # ─── 4. BILDIRISHNOMALAR (NOTIFICATIONS) ──────────────────────────────────
    re_path(r'^notifications/?$', views.NotificationsListView.as_view(), name='notifications_list'),
    re_path(r'^notifications/read-all/?$', views.MarkAllNotificationsReadView.as_view(), name='notifications_read_all'),
    re_path(r'^notifications/(?P<notification_id>\d+)/read/?$', views.MarkNotificationReadView.as_view(), name='notification_mark_read'),

    # ─── 5. XABARLAR VA CHAT (Direktor, Tarbiyachi, Guruh, E'lonlar) ──────────
    re_path(r'^messages/chats/?$', views.ChatRoomsListView.as_view(), name='chat_rooms_list'),
    re_path(r'^messages/chats/(?P<chat_id>[^/]+)/messages/?$', views.ChatMessagesListView.as_view(), name='chat_messages_list'),
    re_path(r'^messages/chats/(?P<chat_id>[^/]+)/send/?$', views.SendChatMessageView.as_view(), name='chat_send_message'),
]
