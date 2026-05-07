"""
core/middleware.py
==================
Injects the current school/org into thread-local storage so that
TenantManager can auto-filter every OrgScopedModel.get_queryset().

The school ID is read from (in priority order):
  1. X-School-ID request header   (direct API callers, Postman, etc.)
  2. request.auth.school_id        (DRF TokenAuthentication / JWT with claim)

The value is cleared in a `finally` block so it never leaks between requests
even when Django reuses threads.
"""

from core.models import set_current_org_id


class TenantMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        org_id = (
            request.META.get('HTTP_X_SCHOOL_ID')
            or getattr(getattr(request, 'auth', None), 'school_id', None)
        )
        set_current_org_id(org_id or None)
        try:
            response = self.get_response(request)
        finally:
            set_current_org_id(None)   # always clean up
        return response
