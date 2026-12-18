from rest_framework.pagination import PageNumberPagination


class OptionalPageNumberPagination(PageNumberPagination):
    """
    Moslashuvchan sahifalash:
    - Flutter mobil ilovasi `?page=` yubormasa, to'g'ridan-to'g'ri JSON ro'yxat (`[...]`) qaytaradi.
    - `?page=` yoki `?page_size=` berilganda standart DRF sahifalangan javob (`count`, `next`, `previous`, `results`) qaytaradi.
    """
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100

    def paginate_queryset(self, queryset, request, view=None):
        if 'page' not in request.query_params and 'page_size' not in request.query_params:
            return None
        return super().paginate_queryset(queryset, request, view=view)


class StandardResultsSetPagination(PageNumberPagination):
    """Katta jadvallar (chiqimlar, SMS loglar va h.k.) uchun standart sahifalash."""
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100
