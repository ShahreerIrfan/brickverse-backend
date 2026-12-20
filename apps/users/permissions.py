from rest_framework.permissions import BasePermission, SAFE_METHODS


def has_user_perm(user, code: str) -> bool:
    """Return True if user is authenticated admin or staff with the given permission code."""
    if not user or not user.is_authenticated or not getattr(user, 'is_active', True):
        return False
    if getattr(user, 'is_admin_role', False) or getattr(user, 'is_superuser', False):
        return True
    checker = getattr(user, 'has_perm_code', None)
    if callable(checker):
        return bool(checker(code))
    return False


class IsAdminRole(BasePermission):
    """
    Permission check for Admin role.
    Strictly permits only authenticated users with Admin role, staff flag, or superuser status.
    Rejects anonymous or regular customer requests (401/403).
    """
    def has_permission(self, request, view):
        return bool(
            request.user and
            request.user.is_authenticated and
            (getattr(request.user, 'is_admin_role', False) or request.user.is_staff or request.user.is_superuser)
        )


class HasAnyAdminPermission(BasePermission):
    """Allows Admin or Custom Role (staff) users who hold at least one admin permission."""
    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if getattr(user, 'is_admin_role', False) or user.is_superuser:
            return True
        checker = getattr(user, 'has_any_admin_permission', None)
        return bool(checker and checker())


class IsAdminOrReadOnly(BasePermission):
    """
    Allows read-only access (GET, HEAD, OPTIONS) to any user or visitor.
    Requires authenticated Admin role (or view's `permission_map` permission) for modifying operations.
    """
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if getattr(user, 'is_admin_role', False) or user.is_superuser:
            return True

        perm_map = getattr(view, 'permission_map', None)
        if isinstance(perm_map, dict):
            code = perm_map.get(request.method)
            if code:
                return has_user_perm(user, code)
        required_perm = getattr(view, 'required_permission', None)
        if required_perm:
            return has_user_perm(user, required_perm)
        return bool(user.is_staff)


class HasModulePermission(BasePermission):
    """
    Checks view.permission_map[request.method] or view.required_permission.
    Admins always pass; Custom Role users pass only if they hold the matching permission code.
    """
    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if getattr(user, 'is_admin_role', False) or user.is_superuser:
            return True

        perm_map = getattr(view, 'permission_map', None)
        if isinstance(perm_map, dict):
            code = perm_map.get(request.method)
            if code:
                return has_user_perm(user, code)

        required_perm = getattr(view, 'required_permission', None)
        if required_perm:
            return has_user_perm(user, required_perm)

        return False


def require_permissions(*codes: str):
    """Factory returning a DRF permission class requiring any of the given permission codes."""
    class _RequiredPerm(BasePermission):
        def has_permission(self, request, view):
            user = request.user
            if not user or not user.is_authenticated:
                return False
            if getattr(user, 'is_admin_role', False) or user.is_superuser:
                return True
            return any(has_user_perm(user, code) for code in codes)

    _RequiredPerm.__name__ = f"Require_{'_'.join(codes)}"
    return _RequiredPerm
