from django.db.models import Q
from rest_framework import permissions

from kindergarten.eskiz_service import normalize_uz_phone
from kindergarten.models import Child, Group


def get_user_mobile_role(user) -> str:
    """
    Foydalanuvchining mobil API dagi samarali rolini aniqlaydi:
      - 'admin'   : Superuser, DIRECTOR yoki MANAGER
      - 'teacher' : TEACHER yoki ASSISTANT (yoki NURSE)
      - 'parent'  : Ota-ona (yoki oddiy foydalanuvchi)
    """
    if not user or not user.is_authenticated:
        return 'parent'

    if user.is_superuser or getattr(user, 'role', '') in ('DIRECTOR', 'MANAGER'):
        return 'admin'

    if getattr(user, 'role', '') in ('TEACHER', 'ASSISTANT', 'NURSE'):
        return 'teacher'

    profile = getattr(user, 'mobile_profile', None)
    if profile and profile.mobile_role:
        return profile.mobile_role

    return 'parent'


def is_admin_role(user) -> bool:
    return get_user_mobile_role(user) == 'admin'


def is_staff_role(user) -> bool:
    return get_user_mobile_role(user) in ('admin', 'teacher')


def get_user_normalized_phone(user):
    """Foydalanuvchi telefon raqamini `998XXXXXXXXX` ko'rinishida qaytaradi."""
    if not user:
        return None
    norm = normalize_uz_phone(getattr(user, 'phone_number', None))
    if norm:
        return norm
    # Agar username parent_998... ko'rinishida bo'lsa
    uname = getattr(user, 'username', '') or ''
    if uname.startswith('parent_'):
        return normalize_uz_phone(uname.replace('parent_', '', 1))
    return normalize_uz_phone(uname)


def build_phone_match_q(field_name: str, normalized_phone: str) -> Q:
    """
    Bazada turlicha formatda saqlangan (`+998 90 ...`, `99890...`, `90...`) telefon
    raqamlarni oxirgi 9 ta raqami va normalizatsiya qilingan shakli bo'yicha topish.
    """
    if not normalized_phone:
        return Q(pk__in=[])
    last9 = normalized_phone[-9:]
    # Bazada bo'shliq yoki tire bo'lishi mumkinligini inobatga olib aniq + oxirgi 4/9 moslik
    return (
        Q(**{f'{field_name}__icontains': normalized_phone})
        | Q(**{f'{field_name}__icontains': last9})
        | Q(**{f'{field_name}__icontains': f"{last9[:2]} {last9[2:5]} {last9[5:7]} {last9[7:]}"})
        | Q(**{f'{field_name}__icontains': f"{last9[:2]}-{last9[2:5]}-{last9[5:7]}-{last9[7:]}"})
    )


def get_accessible_children_queryset(user):
    """
    Rol va egalik (ownership) qoidasiga ko'ra foydalanuvchi ko'rishi mumkin bo'lgan
    faol va arxivlanmagan bolalar QuerySet'ini qaytaradi:
      - admin   : barcha faol/arxivlanmagan bolalar
      - teacher : o'zi biriktirilgan guruhlardagi bolalar
      - parent  : faqat o'z telefon raqamiga mos `Child.parent_phone` li bolalar
    """
    base_qs = Child.objects.filter(is_archived=False, is_active=True).select_related('group', 'group__primary_teacher')
    role = get_user_mobile_role(user)

    if role == 'admin':
        return base_qs

    if role == 'teacher':
        return base_qs.filter(
            Q(group__primary_teacher=user) | Q(group__assistant_teacher=user)
        ).distinct()

    # Parent ownership: faqat o'z telefon raqami bilan mos tushadigan bolalar
    user_phone = get_user_normalized_phone(user)
    if not user_phone:
        return base_qs.none()

    # Aniq normalizatsiya orqali tekshirish (bazadagi har qanday formatdagi raqam uchun 100% aniq)
    matched_ids = [
        cid
        for cid, phone in Child.objects.filter(is_archived=False, is_active=True).values_list('id', 'parent_phone')
        if normalize_uz_phone(phone) == user_phone
    ]
    return base_qs.filter(id__in=matched_ids)


def get_accessible_groups_queryset(user):
    """Rol va egalik bo'yicha foydalanuvchiga ruxsat etilgan guruhlar."""
    role = get_user_mobile_role(user)
    base_qs = Group.objects.select_related('primary_teacher', 'assistant_teacher').order_by('name')

    if role == 'admin':
        return base_qs

    if role == 'teacher':
        return base_qs.filter(Q(primary_teacher=user) | Q(assistant_teacher=user)).distinct()

    child_group_ids = get_accessible_children_queryset(user).exclude(group__isnull=True).values_list('group_id', flat=True).distinct()
    return base_qs.filter(id__in=child_group_ids)


class IsAdminOrManagerAPI(permissions.BasePermission):
    """Faqat Direktor, Menejer va Superuser uchun ruxsat (masalan: chiqimlar, umumiy moliya)."""
    message = "Ushbu bo'limga faqat Direktor yoki Menejer kirishi mumkin."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and is_admin_role(request.user))


class IsStaffOrReadOnlyAPI(permissions.BasePermission):
    """
    O'qish (GET/HEAD/OPTIONS) barcha autentifikatsiya qilingan foydalanuvchilarga,
    yozish (POST/PUT/PATCH/DELETE) esa faqat tarbiyachi va rahbariyatga ruxsat etiladi.
    """
    message = "Ma'lumot kiritish yoki o'zgartirish faqat xodimlar uchun ruxsat etilgan."

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        if request.method in permissions.SAFE_METHODS:
            return True
        return is_staff_role(request.user)
