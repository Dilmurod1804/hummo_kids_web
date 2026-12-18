from datetime import datetime, timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from kindergarten.eskiz_service import EskizSMSService, normalize_uz_phone
from kindergarten.models import ChatMessage, Child, Group, SMSLog, User
from .models import (
    ChildDailyReport,
    ChildMoment,
    DailyActivity,
    DailyFoodMenu,
    MobileNotification,
    PaymentGatewayTransaction,
    UserMobileProfile,
)
from .payment_gateways import is_click_configured, is_payme_configured
from .permissions import (
    get_accessible_children_queryset,
    get_accessible_groups_queryset,
    get_user_mobile_role,
    is_admin_role,
    is_staff_role,
)
from .push_service import is_fcm_configured, send_push_to_users


def mobile_staff_required(view_func):
    """Faqat bog'cha xodimlari (Direktor, Menejer, Tarbiyachi, Yordamchi, Oshpaz, Hamshira)."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        role = getattr(request.user, 'role', '')
        if request.user.is_superuser or role in ('DIRECTOR', 'MANAGER', 'TEACHER', 'ASSISTANT', 'NURSE', 'COOK'):
            return view_func(request, *args, **kwargs)
        messages.error(request, "Mobil ilova boshqaruv bo'limiga kirish huquqingiz yo'q.")
        return redirect('dashboard')
    return _wrapped


def mobile_admin_required(view_func):
    """Faqat Direktor, Menejer va Superuser."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        if is_admin_role(request.user):
            return view_func(request, *args, **kwargs)
        messages.error(request, "Ushbu bo'lim faqat Direktor va Menejer uchun ochiq.")
        return redirect('mobile_portal:hub')
    return _wrapped


def _parse_web_date(raw_val):
    if not raw_val:
        return timezone.localdate()
    try:
        return datetime.strptime(str(raw_val).strip(), '%Y-%m-%d').date()
    except ValueError:
        return timezone.localdate()


def _find_parent_users_for_children(children_qs):
    """Berilgan bolalarning ota-onalariga tegishli mobil User'larni topadi."""
    parent_phones = {
        normalize_uz_phone(p)
        for p in children_qs.values_list('parent_phone', flat=True)
        if normalize_uz_phone(p)
    }
    if not parent_phones:
        return []
    matched_users = []
    for u in User.objects.filter(is_active=True):
        if normalize_uz_phone(u.phone_number) in parent_phones:
            matched_users.append(u)
    return matched_users


@login_required
@mobile_staff_required
def mobile_hub_view(request):
    """Mobil Ilova Boshqaruvi — Umumiy Boshqaruv Markazi."""
    today = timezone.localdate()
    groups = get_accessible_groups_queryset(request.user)
    children = get_accessible_children_queryset(request.user)
    child_ids = list(children.values_list('id', flat=True))

    eskiz = EskizSMSService()
    unread_parent_msgs = ChatMessage.objects.filter(
        Q(room_name__startswith='direct_') | Q(room_name='announcements'),
        is_read=False,
    ).exclude(sender=request.user).count()

    context = {
        'today': today,
        'is_admin': is_admin_role(request.user),
        'stats': {
            'mobile_users': UserMobileProfile.objects.count(),
            'mobile_parents': UserMobileProfile.objects.filter(mobile_role='parent').count(),
            'push_devices': UserMobileProfile.objects.exclude(push_token__isnull=True).exclude(push_token='').count(),
            'today_reports': ChildDailyReport.objects.filter(date=today, child_id__in=child_ids).count(),
            'total_children': len(child_ids),
            'today_menu': DailyFoodMenu.objects.filter(date=today).count(),
            'today_activities': DailyActivity.objects.filter(date=today).count(),
            'moments_count': ChildMoment.objects.count(),
            'notifications_count': MobileNotification.objects.count(),
            'unread_parent_msgs': unread_parent_msgs,
            'sms_sent_count': SMSLog.objects.filter(status='SENT').count(),
            'gateway_tx_count': PaymentGatewayTransaction.objects.filter(status='PERFORMED').count(),
        },
        'integrations': {
            'eskiz': eskiz.is_configured(),
            'fcm': is_fcm_configured(),
            'payme': is_payme_configured(),
            'click': is_click_configured(),
        },
        'groups_count': groups.count(),
    }
    return render(request, 'mobile_portal/hub.html', context)


@login_required
@mobile_staff_required
def mobile_daily_reports_view(request):
    """Kunlik Bola Hisoboti (kayfiyat, uyqu, ovqatlanish, mashg'ulot, izoh)."""
    selected_date = _parse_web_date(request.GET.get('date') or request.POST.get('date'))
    groups = list(get_accessible_groups_queryset(request.user))
    selected_group_id = request.GET.get('group') or request.POST.get('group')
    if not selected_group_id and groups:
        selected_group_id = str(groups[0].id)

    children_qs = get_accessible_children_queryset(request.user).order_by('first_name', 'last_name')
    if selected_group_id and str(selected_group_id).isdigit():
        children_qs = children_qs.filter(group_id=int(selected_group_id))
    children = list(children_qs)

    if request.method == 'POST':
        child_id = request.POST.get('child_id')
        notify_parent = request.POST.get('notify_parent') == 'on'
        target_child = get_object_or_404(get_accessible_children_queryset(request.user), pk=child_id)

        report, _ = ChildDailyReport.objects.update_or_create(
            child=target_child,
            date=selected_date,
            defaults={
                'mood': request.POST.get('mood', "A'lo").strip() or "A'lo",
                'sleep_duration': request.POST.get('sleep_duration', '2 soat').strip() or '2 soat',
                'meals_score': request.POST.get('meals_score', '100%').strip() or '100%',
                'activities_completed': request.POST.get('activities_completed', '4 ta').strip() or '4 ta',
                'teacher_comment': request.POST.get('teacher_comment', '').strip(),
                'created_by': request.user,
            },
        )
        if notify_parent:
            parents = _find_parent_users_for_children(Child.objects.filter(pk=target_child.pk))
            for p_user in parents:
                MobileNotification.objects.create(
                    user=p_user,
                    child=target_child,
                    title=f"{target_child.first_name}ning kunlik hisoboti tayyor",
                    subtitle=f"Kayfiyat: {report.mood} · Ovqat: {report.meals_score} · Uyqu: {report.sleep_duration}",
                    description=report.teacher_comment or "Bugungi kunlik hisobot yangilandi.",
                    notification_type='report',
                    action_label="Hisobotni ko'rish",
                    is_unread=True,
                )
            if parents:
                send_push_to_users(
                    parents,
                    title=f"{target_child.first_name} — kunlik hisobot",
                    body=f"Kayfiyat: {report.mood}, Ovqat: {report.meals_score}, Uyqu: {report.sleep_duration}",
                    data={'type': 'report', 'child_id': str(target_child.id)},
                )
        messages.success(request, f"{target_child.full_name} uchun {selected_date.strftime('%d.%m.%Y')} hisoboti saqlandi.")
        return redirect(f"{request.path}?date={selected_date.strftime('%Y-%m-%d')}&group={selected_group_id or ''}")

    reports_map = {
        r.child_id: r
        for r in ChildDailyReport.objects.filter(date=selected_date, child__in=children)
    }
    rows = [{'child': c, 'report': reports_map.get(c.id)} for c in children]

    return render(request, 'mobile_portal/daily_reports.html', {
        'selected_date': selected_date,
        'groups': groups,
        'selected_group_id': str(selected_group_id or ''),
        'rows': rows,
    })


@login_required
@mobile_staff_required
def mobile_food_menu_view(request):
    """Kunlik Taomnoma boshqaruvi."""
    selected_date = _parse_web_date(request.GET.get('date') or request.POST.get('date'))
    groups = list(get_accessible_groups_queryset(request.user))
    selected_group_id = request.GET.get('group') or request.POST.get('group') or ''

    if request.method == 'POST':
        action = request.POST.get('action', 'create')
        if action == 'delete':
            item = get_object_or_404(DailyFoodMenu, pk=request.POST.get('item_id'))
            item.delete()
            messages.success(request, "Taomnoma bandi o'chirildi.")
        elif action == 'copy_yesterday':
            prev_date = selected_date - timedelta(days=1)
            prev_items = DailyFoodMenu.objects.filter(date=prev_date)
            created_cnt = 0
            for pi in prev_items:
                DailyFoodMenu.objects.create(
                    date=selected_date,
                    group=pi.group,
                    meal_type=pi.meal_type,
                    time=pi.time,
                    title=pi.title,
                    description=pi.description,
                    calories=pi.calories,
                    is_completed=False,
                    sort_order=pi.sort_order,
                )
                created_cnt += 1
            if created_cnt:
                messages.success(request, f"Kechagi ({prev_date.strftime('%d.%m.%Y')}) {created_cnt} ta taom bugunga ko'chirildi.")
            else:
                messages.warning(request, "Kechagi sana uchun taomnoma topilmadi.")
        elif action == 'toggle_completed':
            item = get_object_or_404(DailyFoodMenu, pk=request.POST.get('item_id'))
            item.is_completed = not item.is_completed
            item.save(update_fields=['is_completed'])
        else:
            grp = None
            raw_grp = request.POST.get('meal_group')
            if raw_grp and str(raw_grp).isdigit():
                grp = Group.objects.filter(pk=int(raw_grp)).first()
            DailyFoodMenu.objects.create(
                date=selected_date,
                group=grp,
                meal_type=request.POST.get('meal_type', 'Nonushta').strip(),
                time=request.POST.get('time', '08:30').strip(),
                title=request.POST.get('title', '').strip(),
                description=request.POST.get('description', '').strip(),
                calories=request.POST.get('calories', '').strip(),
                is_completed=request.POST.get('is_completed') == 'on',
            )
            messages.success(request, "Yangi taom taomnomaga qo'shildi.")
        return redirect(f"{request.path}?date={selected_date.strftime('%Y-%m-%d')}&group={selected_group_id}")

    qs = DailyFoodMenu.objects.filter(date=selected_date).select_related('group')
    if selected_group_id and str(selected_group_id).isdigit():
        qs = qs.filter(Q(group__isnull=True) | Q(group_id=int(selected_group_id)))

    return render(request, 'mobile_portal/food_menu.html', {
        'selected_date': selected_date,
        'groups': groups,
        'selected_group_id': str(selected_group_id),
        'items': qs,
    })


@login_required
@mobile_staff_required
def mobile_activities_view(request):
    """Kunlik Mashg'ulotlar Jadvali boshqaruvi."""
    selected_date = _parse_web_date(request.GET.get('date') or request.POST.get('date'))
    groups = list(get_accessible_groups_queryset(request.user))
    selected_group_id = request.GET.get('group') or request.POST.get('group') or ''

    if request.method == 'POST':
        action = request.POST.get('action', 'create')
        if action == 'delete':
            item = get_object_or_404(DailyActivity, pk=request.POST.get('item_id'))
            item.delete()
            messages.success(request, "Mashg'ulot o'chirildi.")
        elif action == 'set_status':
            item = get_object_or_404(DailyActivity, pk=request.POST.get('item_id'))
            new_status = request.POST.get('status', 'completed')
            if new_status in ('completed', 'ongoing', 'upcoming'):
                item.status = new_status
                item.save(update_fields=['status'])
        elif action == 'copy_yesterday':
            prev_date = selected_date - timedelta(days=1)
            prev_items = DailyActivity.objects.filter(date=prev_date)
            cnt = 0
            for pi in prev_items:
                DailyActivity.objects.create(
                    date=selected_date,
                    group=pi.group,
                    time=pi.time,
                    title=pi.title,
                    description=pi.description,
                    teacher_name=pi.teacher_name,
                    status='upcoming',
                    sort_order=pi.sort_order,
                )
                cnt += 1
            if cnt:
                messages.success(request, f"Kechagi {cnt} ta mashg'ulot bugunga ko'chirildi.")
            else:
                messages.warning(request, "Kechagi sana uchun mashg'ulot topilmadi.")
        else:
            grp = None
            raw_grp = request.POST.get('act_group')
            if raw_grp and str(raw_grp).isdigit():
                grp = Group.objects.filter(pk=int(raw_grp)).first()
            DailyActivity.objects.create(
                date=selected_date,
                group=grp,
                time=request.POST.get('time', '10:00').strip(),
                title=request.POST.get('title', '').strip(),
                description=request.POST.get('description', '').strip(),
                teacher_name=request.POST.get('teacher_name', '').strip() or (request.user.get_full_name() or request.user.username),
                status=request.POST.get('status', 'upcoming'),
            )
            messages.success(request, "Mashg'ulot jadvalga qo'shildi.")
        return redirect(f"{request.path}?date={selected_date.strftime('%Y-%m-%d')}&group={selected_group_id}")

    qs = DailyActivity.objects.filter(date=selected_date).select_related('group')
    if selected_group_id and str(selected_group_id).isdigit():
        qs = qs.filter(Q(group__isnull=True) | Q(group_id=int(selected_group_id)))

    return render(request, 'mobile_portal/activities.html', {
        'selected_date': selected_date,
        'groups': groups,
        'selected_group_id': str(selected_group_id),
        'items': qs,
    })


@login_required
@mobile_staff_required
def mobile_moments_view(request):
    """Fotogalereya / Lahzalar boshqaruvi."""
    groups = list(get_accessible_groups_queryset(request.user))
    children = list(get_accessible_children_queryset(request.user).order_by('first_name'))

    if request.method == 'POST':
        action = request.POST.get('action', 'upload')
        if action == 'delete':
            m = get_object_or_404(ChildMoment, pk=request.POST.get('moment_id'))
            m.delete()
            messages.success(request, "Rasm galereyadan o'chirildi.")
        else:
            child_obj = None
            group_obj = None
            raw_child = request.POST.get('child_id')
            raw_group = request.POST.get('group_id')
            if raw_child and str(raw_child).isdigit():
                child_obj = get_accessible_children_queryset(request.user).filter(pk=int(raw_child)).first()
                if child_obj:
                    group_obj = child_obj.group
            elif raw_group and str(raw_group).isdigit():
                group_obj = get_accessible_groups_queryset(request.user).filter(pk=int(raw_group)).first()

            moment = ChildMoment.objects.create(
                child=child_obj,
                group=group_obj,
                title=request.POST.get('title', 'Yangi lahza').strip() or 'Yangi lahza',
                caption=request.POST.get('caption', '').strip(),
                image=request.FILES.get('image'),
                uploaded_by=request.user,
            )

            if request.POST.get('notify_parents') == 'on':
                target_children = Child.objects.filter(pk=child_obj.pk) if child_obj else (
                    Child.objects.filter(group=group_obj, is_archived=False, is_active=True) if group_obj else get_accessible_children_queryset(request.user)
                )
                parents = _find_parent_users_for_children(target_children)
                for p_user in parents:
                    MobileNotification.objects.create(
                        user=p_user,
                        child=child_obj,
                        title=f"Yangi rasm: {moment.title}",
                        subtitle=group_obj.name if group_obj else "Humo Kids galereyasi",
                        description=moment.caption or "Fotogalereyaga yangi lahza yuklandi.",
                        notification_type='event',
                        action_label="Galereyani ko'rish",
                        is_unread=True,
                    )
                if parents:
                    send_push_to_users(parents, title=f"Yangi rasm: {moment.title}", body=moment.caption or "Fotogalereyada yangi rasm!")

            messages.success(request, "Rasm mobil ilova fotogalereyasiga yuklandi.")
        return redirect('mobile_portal:moments')

    moments = ChildMoment.objects.select_related('child', 'group', 'uploaded_by').order_by('-taken_at')[:60]
    return render(request, 'mobile_portal/moments.html', {
        'groups': groups,
        'children': children,
        'moments': moments,
    })


@login_required
@mobile_staff_required
def mobile_notifications_view(request):
    """Ota-onalarga In-App + Firebase Push bildirishnoma yuborish."""
    groups = list(get_accessible_groups_queryset(request.user))
    parent_profiles = UserMobileProfile.objects.filter(mobile_role='parent', user__is_active=True).select_related('user')

    if request.method == 'POST':
        target_type = request.POST.get('target_type', 'ALL_PARENTS')
        title = request.POST.get('title', '').strip()
        subtitle = request.POST.get('subtitle', '').strip()
        description = request.POST.get('description', '').strip()
        notif_type = request.POST.get('notification_type', 'event')
        action_label = request.POST.get('action_label', '').strip() or None
        send_push = request.POST.get('send_push') == 'on'

        if not title:
            messages.error(request, "Bildirishnoma sarlavhasini kiriting.")
            return redirect('mobile_portal:notifications')

        target_users = []
        if target_type == 'ALL_PARENTS':
            target_users = [p.user for p in parent_profiles]
        elif target_type == 'GROUP':
            raw_gid = request.POST.get('group_id')
            if raw_gid and str(raw_gid).isdigit():
                grp_children = Child.objects.filter(group_id=int(raw_gid), is_archived=False, is_active=True)
                target_users = _find_parent_users_for_children(grp_children)
        elif target_type == 'USER':
            raw_uid = request.POST.get('user_id')
            if raw_uid and str(raw_uid).isdigit():
                u = User.objects.filter(pk=int(raw_uid), is_active=True).first()
                if u:
                    target_users = [u]

        created_count = 0
        for u in target_users:
            MobileNotification.objects.create(
                user=u,
                title=title,
                subtitle=subtitle or (request.user.get_full_name() or request.user.username),
                description=description,
                notification_type=notif_type,
                action_label=action_label,
                is_unread=True,
            )
            created_count += 1

        push_stats = {'sent': 0, 'total_tokens': 0}
        if send_push and target_users:
            push_stats = send_push_to_users(
                target_users,
                title=title,
                body=description or subtitle or title,
                data={'type': notif_type},
            )

        if created_count > 0:
            msg = f"{created_count} nafar foydalanuvchiga bildirishnoma yuborildi."
            if send_push and push_stats['total_tokens'] > 0:
                msg += f" (FCM Push: {push_stats['sent']}/{push_stats['total_tokens']})"
            messages.success(request, msg)
        else:
            messages.warning(request, "Tanlangan yo'nalish bo'yicha mobil ilovaga kirgan ota-onalar topilmadi.")
        return redirect('mobile_portal:notifications')

    recent_notifications = MobileNotification.objects.select_related('user', 'child').order_by('-created_at')[:50]
    return render(request, 'mobile_portal/notifications.html', {
        'groups': groups,
        'parent_profiles': parent_profiles,
        'recent_notifications': recent_notifications,
        'fcm_configured': is_fcm_configured(),
    })


@login_required
@mobile_staff_required
def mobile_parent_chat_view(request):
    """Web Chat ↔ Mobil Ilova Ota-onalar Chati (shaxsiy xabarlar + umumiy e'lonlar)."""
    parent_profiles = list(
        UserMobileProfile.objects.filter(mobile_role='parent', user__is_active=True).select_related('user').order_by('user__first_name')
    )

    rooms = [
        {
            'id': 'announcements',
            'name': "Bog'cha e'lonlari (Barcha ota-onalar)",
            'subtitle': "Umumiy kanal",
            'recipient_id': None,
            'unread': ChatMessage.objects.filter(room_name='announcements', is_read=False).exclude(sender=request.user).count(),
        }
    ]
    for grp in get_accessible_groups_queryset(request.user):
        rid = f"group_{grp.id}"
        rooms.append({
            'id': rid,
            'name': f"Guruh: {grp.name}",
            'subtitle': f"{grp.children_count} bola",
            'recipient_id': None,
            'unread': ChatMessage.objects.filter(room_name=rid, is_read=False).exclude(sender=request.user).count(),
        })

    for prof in parent_profiles:
        p_user = prof.user
        if is_admin_role(request.user):
            rid = f"director_parent_{p_user.id}"
            sub = f"Direktor ↔ Ota-ona · {p_user.phone_number or ''}".strip(' ·')
        else:
            lo, hi = sorted([request.user.id, p_user.id])
            rid = f"direct_{lo}_{hi}"
            sub = p_user.phone_number or 'Ota-ona'
        rooms.append({
            'id': rid,
            'name': p_user.get_full_name() or p_user.username,
            'subtitle': sub,
            'recipient_id': p_user.id,
            'unread': ChatMessage.objects.filter(room_name=rid, is_read=False).exclude(sender=request.user).count(),
        })

    active_room_id = request.GET.get('room') or request.POST.get('room') or (rooms[0]['id'] if rooms else 'announcements')
    active_room = next((r for r in rooms if r['id'] == active_room_id), rooms[0] if rooms else None)

    if request.method == 'POST' and active_room:
        text = request.POST.get('message', '').strip()
        if text:
            recipient = User.objects.filter(pk=active_room['recipient_id']).first() if active_room['recipient_id'] else None
            msg = ChatMessage.objects.create(
                sender=request.user,
                recipient=recipient,
                room_name=active_room['id'],
                message=text,
                is_read=False,
            )
            if recipient:
                sender_name = request.user.get_full_name() or request.user.username
                send_push_to_users(
                    [recipient],
                    title=f"{sender_name} (Humo Kids)",
                    body=msg.message[:140],
                    data={'type': 'chat', 'chat_id': active_room['id']},
                )
        return redirect(f"{request.path}?room={active_room['id']}")

    chat_messages = []
    if active_room:
        chat_messages = list(
            ChatMessage.objects.filter(room_name=active_room['id']).select_related('sender').order_by('created_at')[:100]
        )
        ChatMessage.objects.filter(room_name=active_room['id'], is_read=False).exclude(sender=request.user).update(is_read=True)

    return render(request, 'mobile_portal/parent_chat.html', {
        'rooms': rooms,
        'active_room': active_room,
        'chat_messages': chat_messages,
    })


@login_required
@mobile_admin_required
def mobile_users_sms_view(request):
    """Mobil foydalanuvchilar monitoringi, bloklash/tiklash, PIN tozalash, SMSLog va Payme/Click jurnali."""
    if request.method == 'POST':
        action = request.POST.get('action')
        profile_id = request.POST.get('profile_id')
        prof = get_object_or_404(UserMobileProfile.objects.select_related('user'), pk=profile_id)
        if action == 'toggle_active':
            if prof.user.is_superuser:
                messages.error(request, "Superuser hisobini bloklab bo'lmaydi.")
            else:
                prof.user.is_active = not prof.user.is_active
                prof.user.save(update_fields=['is_active'])
                state_lbl = "faollashtirildi" if prof.user.is_active else "bloklandi"
                messages.success(request, f"{prof.user.get_full_name() or prof.user.username} hisobi {state_lbl}.")
        elif action == 'reset_pin':
            prof.pin_hash = None
            prof.pin_failed_attempts = 0
            prof.pin_locked_until = None
            prof.save(update_fields=['pin_hash', 'pin_failed_attempts', 'pin_locked_until', 'updated_at'])
            messages.success(request, f"{prof.user.get_full_name() or prof.user.username} uchun PIN-kod tozalandi.")
        return redirect('mobile_portal:users_sms')

    sms_status = request.GET.get('sms_status', '')
    profiles = UserMobileProfile.objects.select_related('user').order_by('-updated_at')
    sms_logs = SMSLog.objects.select_related('sent_by').order_by('-created_at')
    if sms_status in ('SENT', 'FAILED', 'SKIPPED'):
        sms_logs = sms_logs.filter(status=sms_status)
    sms_logs = sms_logs[:100]

    gateway_txs = PaymentGatewayTransaction.objects.select_related('invoice', 'invoice__child', 'user').order_by('-created_at')[:50]

    return render(request, 'mobile_portal/users_sms.html', {
        'profiles': profiles,
        'sms_logs': sms_logs,
        'sms_status': sms_status,
        'gateway_txs': gateway_txs,
    })
