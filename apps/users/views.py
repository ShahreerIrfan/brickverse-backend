from rest_framework import generics, status, permissions
from rest_framework.views import APIView
from rest_framework.response import Response
import logging
from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from datetime import timedelta
from django.utils import timezone
from .models import User, CustomerUser, AdminUser, EmailOTP, CustomRole, RoleInvite
from .permissions import IsAdminRole, HasModulePermission, HasAnyAdminPermission
from .rbac import PERMISSION_CATALOG, ALL_PERMISSION_CODES, sanitize_permissions
from .authentication import generate_user_token
from .firebase_auth import verify_firebase_id_token
from .serializers import (
    UserSerializer,
    CustomerRegistrationSerializer,
    AdminUserSerializer,
    CustomRoleSerializer,
    RoleInviteSerializer,
)
import secrets
from .utils import generate_otp_code, send_otp_email


class SendSignupOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get('email', '').strip().lower()
        if not email:
            return Response(
                {"error": "Please provide a valid email address."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if user already exists
        if User.objects.filter(email__iexact=email).exists():
            return Response(
                {"error": "An account with this email address already exists. Please log in instead."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Rate limiting: Check if an OTP was sent in the last 60 seconds
        recent_otp = EmailOTP.objects.filter(
            email=email,
            purpose=EmailOTP.PURPOSE_SIGNUP,
            created_at__gte=timezone.now() - timedelta(seconds=60)
        ).first()

        if recent_otp:
            return Response(
                {"error": "Please wait a minute before requesting another OTP."},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )

        otp_code = generate_otp_code()
        expires_at = timezone.now() + timedelta(minutes=10)

        # Invalidate previous unused signup OTPs for this email
        EmailOTP.objects.filter(
            email=email,
            purpose=EmailOTP.PURPOSE_SIGNUP,
            is_used=False
        ).update(is_used=True)

        EmailOTP.objects.create(
            email=email,
            otp=otp_code,
            purpose=EmailOTP.PURPOSE_SIGNUP,
            expires_at=expires_at
        )

        try:
            send_otp_email(to_email=email, otp_code=otp_code, purpose="signup")
        except Exception as e:
            return Response(
                {"error": f"Failed to send email OTP. Please verify your email or try again later. ({str(e)})"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        return Response({
            "success": True,
            "message": f"A 6-digit verification code has been sent to {email}."
        }, status=status.HTTP_200_OK)


class VerifySignupOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get('email', '').strip().lower()
        otp = request.data.get('otp', '').strip()
        password = request.data.get('password', '').strip()
        first_name = request.data.get('first_name', '').strip()
        last_name = request.data.get('last_name', '').strip()
        phone = request.data.get('phone', '').strip()

        if not email or not otp:
            return Response(
                {"error": "Email and 6-digit OTP are required."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Brute-force protection: check failed attempts on this email
        attempts_key = f"otp_verify_attempts_{email}"
        attempts = cache.get(attempts_key, 0)
        max_attempts = 5
        if attempts >= max_attempts:
            return Response(
                {"error": "Too many failed verification attempts. Please request a new verification code."},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )

        if not password or len(password) < 8:
            return Response(
                {"error": "Password must be at least 8 characters long."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if User.objects.filter(email__iexact=email).exists():
            return Response(
                {"error": "An account with this email address already exists. Please log in."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Verify OTP
        otp_obj = EmailOTP.objects.filter(
            email=email,
            otp=otp,
            purpose=EmailOTP.PURPOSE_SIGNUP,
            is_used=False
        ).first()

        if not otp_obj:
            cache.set(attempts_key, attempts + 1, timeout=600)
            return Response(
                {"error": "Invalid verification code. Please check and try again."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if otp_obj.is_expired:
            return Response(
                {"error": "Verification code has expired. Please request a new one."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Clear failed verification attempts on success
        cache.delete(attempts_key)

        # Mark OTP as used
        otp_obj.is_used = True
        otp_obj.save(update_fields=['is_used'])

        # Create Customer User
        user = CustomerUser.objects.create_user(
            email=email,
            password=password,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            is_verified=True
        )

        # Auto login
        login(request, user, backend='apps.users.backends.EmailAuthBackend')
        token = generate_user_token(user)
        user_data = UserSerializer(user).data
        user_data['token'] = token

        return Response({
            "success": True,
            "message": "Account created and verified successfully! Welcome to Kawaii Subete.",
            "user": user_data,
            "token": token
        }, status=status.HTTP_201_CREATED)


class ResendOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get('email', '').strip().lower()
        purpose = request.data.get('purpose', EmailOTP.PURPOSE_SIGNUP)

        if not email:
            return Response(
                {"error": "Please provide your email address."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Rate limiting: 60s
        recent_otp = EmailOTP.objects.filter(
            email=email,
            purpose=purpose,
            created_at__gte=timezone.now() - timedelta(seconds=60)
        ).first()

        if recent_otp:
            return Response(
                {"error": "Please wait 60 seconds before requesting a new code."},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )

        otp_code = generate_otp_code()
        expires_at = timezone.now() + timedelta(minutes=10)

        EmailOTP.objects.filter(
            email=email,
            purpose=purpose,
            is_used=False
        ).update(is_used=True)

        EmailOTP.objects.create(
            email=email,
            otp=otp_code,
            purpose=purpose,
            expires_at=expires_at
        )

        try:
            send_otp_email(to_email=email, otp_code=otp_code, purpose=purpose)
        except Exception as e:
            return Response(
                {"error": f"Failed to send email. ({str(e)})"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        return Response({
            "success": True,
            "message": f"A new verification code has been sent to {email}."
        }, status=status.HTTP_200_OK)


class RegisterCustomerView(generics.CreateAPIView):
    queryset = CustomerUser.objects.all()
    serializer_class = CustomerRegistrationSerializer
    permission_classes = [permissions.AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        login(request, user, backend='apps.users.backends.EmailAuthBackend')
        token = generate_user_token(user)
        user_data = UserSerializer(user).data
        user_data['token'] = token
        return Response({
            "message": "Account created successfully! Welcome to Kawaii Subete.",
            "user": user_data,
            "token": token
        }, status=status.HTTP_201_CREATED)



class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get('email', '').strip().lower()
        password = request.data.get('password', '')

        if not email or not password:
            return Response(
                {"error": "Please provide both email and password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # N-03 fix: Key rate-limiting on verified Cloudflare client IP rather than spoofable X-Forwarded-For
        client_ip = request.META.get('HTTP_CF_CONNECTING_IP') or request.META.get('REMOTE_ADDR', '127.0.0.1')
        ip_lockout_key = f"login_failed_ip_{client_ip}"
        email_lockout_key = f"login_failed_attempts_{email}"

        failed_ip_attempts = cache.get(ip_lockout_key, 0)
        failed_email_attempts = cache.get(email_lockout_key, 0)

        if failed_email_attempts >= 5 or failed_ip_attempts >= 8:
            resp = Response(
                {"error": "Too many failed login attempts. Please try again in 15 minutes."},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )
            resp['Retry-After'] = '900'
            return resp

        user = authenticate(request, email=email, password=password)
        if user is None:
            cache.set(email_lockout_key, failed_email_attempts + 1, timeout=900)
            cache.set(ip_lockout_key, failed_ip_attempts + 1, timeout=900)
            return Response(
                {"error": "Invalid email or password. Please try again."},
                status=status.HTTP_401_UNAUTHORIZED
            )

        # Clear failed login attempts on successful login
        cache.delete(email_lockout_key)
        cache.delete(ip_lockout_key)

        if user.role == User.ROLE_STAFF and not user.is_superuser and user.custom_role is None:
            return Response(
                {"error": "Invalid email or password. Please try again."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        login(request, user, backend='apps.users.backends.EmailAuthBackend')
        token = generate_user_token(user)
        user_data = UserSerializer(user).data
        user_data['token'] = token
        return Response({
            "message": f"Welcome back, {user.first_name or user.email}!",
            "user": user_data,
            "token": token
        }, status=status.HTTP_200_OK)


class LogoutView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        logout(request)
        response = Response({"message": "Logged out successfully."}, status=status.HTTP_200_OK)
        response.delete_cookie('sessionid')
        return response


class CurrentUserProfileView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        if request.user.is_authenticated:
            token = generate_user_token(request.user)
            user_data = UserSerializer(request.user).data
            user_data['token'] = token
            return Response({
                "authenticated": True,
                "user": user_data,
                "token": token
            })
        return Response({"authenticated": False, "user": None})


class CustomerListView(generics.ListAPIView):
    permission_classes = [HasModulePermission]
    required_permission = 'users.view'
    queryset = CustomerUser.objects.all().select_related('customer_profile').order_by('-created_at')
    serializer_class = UserSerializer
    pagination_class = None


class AdminUserListView(generics.ListAPIView):
    permission_classes = [HasModulePermission]
    required_permission = 'users.view'
    queryset = AdminUser.objects.all().order_by('-created_at')
    serializer_class = AdminUserSerializer
    pagination_class = None


class AllUsersListView(generics.ListCreateAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {
        'GET': 'users.view',
        'POST': 'users.create',
    }
    serializer_class = UserSerializer
    pagination_class = None

    def get_queryset(self):
        queryset = User.objects.all().select_related('customer_profile', 'custom_role').order_by('-created_at')
        role = self.request.query_params.get('role')
        search = self.request.query_params.get('search')
        if role and role.lower() != 'all':
            queryset = queryset.filter(role=role.lower())
        if search:
            from django.db.models import Q
            queryset = queryset.filter(
                Q(email__icontains=search) |
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search) |
                Q(phone__icontains=search)
            )
        return queryset

    def create(self, request, *args, **kwargs):
        email = (request.data.get('email') or '').strip().lower()
        if email:
            existing = User.objects.filter(
                email__iexact=email,
                role=User.ROLE_STAFF,
                custom_role__isnull=True,
                is_superuser=False,
            ).first()
            if existing:
                custom_role_id = request.data.get('custom_role')
                if custom_role_id:
                    existing.custom_role_id = custom_role_id
                if request.data.get('first_name') is not None:
                    existing.first_name = request.data.get('first_name', '')
                if request.data.get('last_name') is not None:
                    existing.last_name = request.data.get('last_name', '')
                password = request.data.get('password')
                if password:
                    existing.set_password(password)
                existing.is_active = True
                existing.save()
                return Response(UserSerializer(existing).data, status=status.HTTP_201_CREATED)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        request_user = self.request.user
        role = (self.request.data.get('role') or User.ROLE_CUSTOMER).strip().lower()
        # Prevent non-admin staff from creating admin accounts
        if role == User.ROLE_ADMIN and not getattr(request_user, 'is_admin_role', False):
            role = User.ROLE_STAFF
        if role not in (User.ROLE_ADMIN, User.ROLE_STAFF, User.ROLE_CUSTOMER):
            role = User.ROLE_CUSTOMER

        password = self.request.data.get('password', 'User1234!')
        extra_perms = sanitize_permissions(self.request.data.get('extra_permissions', []))
        user = serializer.save(
            role=role,
            is_staff=(role == User.ROLE_ADMIN),
            extra_permissions=extra_perms if role == User.ROLE_STAFF else [],
        )
        user.set_password(password)
        user.save()


class UserDetailUpdateView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {
        'GET': 'users.view',
        'PATCH': 'users.edit',
        'PUT': 'users.edit',
        'DELETE': 'users.delete',
    }
    queryset = User.objects.all().select_related('custom_role')
    serializer_class = UserSerializer
    lookup_field = 'id'

    def perform_update(self, serializer):
        request_user = self.request.user
        role = self.request.data.get('role')
        password = self.request.data.get('password')
        extra_perms = self.request.data.get('extra_permissions', None)
        user = serializer.save()

        is_super = bool(request_user and request_user.is_authenticated and (request_user.is_superuser or getattr(request_user, 'is_admin_role', False)))

        if role in (User.ROLE_ADMIN, User.ROLE_STAFF, User.ROLE_CUSTOMER):
            # Only full admins can promote/demote admin accounts
            if role == User.ROLE_ADMIN and not is_super:
                pass
            elif user.is_admin_role and not is_super:
                pass
            else:
                user.role = role
                user.is_staff = (role == User.ROLE_ADMIN)
                if role != User.ROLE_STAFF:
                    user.custom_role = None
                    user.extra_permissions = []
                user.save(update_fields=['role', 'is_staff', 'custom_role', 'extra_permissions'])

        if extra_perms is not None and user.role == User.ROLE_STAFF:
            user.extra_permissions = sanitize_permissions(extra_perms)
            user.save(update_fields=['extra_permissions'])

        if password and str(password).strip():
            user.set_password(str(password).strip())
            user.save()


class ChangePasswordView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        current_password = request.data.get('current_password', '')
        new_password = request.data.get('new_password', '')
        confirm_password = request.data.get('confirm_password', '')

        user = request.user
        if not user or not user.is_authenticated:
            return Response({"error": "User account not identified. Please log in first."}, status=status.HTTP_401_UNAUTHORIZED)

        if not current_password:
            return Response({"error": "Current password is required."}, status=status.HTTP_400_BAD_REQUEST)

        if not user.check_password(current_password):
            return Response({"error": "Current password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)

        if not new_password or len(str(new_password).strip()) < 8:
            return Response({"error": "New password must be at least 8 characters long."}, status=status.HTTP_400_BAD_REQUEST)

        if confirm_password and str(new_password).strip() != str(confirm_password).strip():
            return Response({"error": "New password confirmation does not match."}, status=status.HTTP_400_BAD_REQUEST)

        user.set_password(str(new_password).strip())
        user.save()
        return Response({"success": True, "message": "Password updated successfully!"}, status=status.HTTP_200_OK)


class GoogleAuthView(APIView):
    """Verify a Firebase ID token from Google Sign-In and issue a Kawaii Subete session + Bearer token."""
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        id_token = (request.data.get('id_token') or '').strip()
        if not id_token:
            return Response(
                {"error": "Google authentication token is required."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            decoded = verify_firebase_id_token(id_token)
        except Exception as exc:
            logging.getLogger(__name__).warning("Firebase ID token verification failed: %s: %s", type(exc).__name__, exc)
            return Response(
                {"error": "Invalid or expired Google sign-in token. Please try again."},
                status=status.HTTP_401_UNAUTHORIZED
            )

        email = (decoded.get('email') or '').strip().lower()
        if not email:
            return Response(
                {"error": "Google account did not provide an email address."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not decoded.get('email_verified', False):
            return Response(
                {"error": "Please verify your Google email address before signing in."},
                status=status.HTTP_403_FORBIDDEN
            )

        display_name = (decoded.get('name') or '').strip()
        name_parts = display_name.split(' ', 1) if display_name else []
        first_name = (name_parts[0] if len(name_parts) >= 1 else '').strip()[:150]
        last_name = (name_parts[1] if len(name_parts) > 1 else '').strip()[:150]
        picture = (decoded.get('picture') or '').strip()
        safe_avatar = picture if len(picture) <= 255 else ''

        user = User.objects.filter(email__iexact=email).first()
        created = False

        if user:
            if not user.is_active:
                return Response(
                    {"error": "This account has been deactivated. Please contact support."},
                    status=status.HTTP_403_FORBIDDEN
                )
            updated_fields = []
            if not user.is_verified:
                user.is_verified = True
                updated_fields.append('is_verified')
            if not user.first_name and first_name:
                user.first_name = first_name
                updated_fields.append('first_name')
            if not user.last_name and last_name:
                user.last_name = last_name
                updated_fields.append('last_name')
            if not user.avatar and safe_avatar:
                user.avatar = safe_avatar
                updated_fields.append('avatar')
            if updated_fields:
                user.save(update_fields=updated_fields)
        else:
            user = User.objects.create_user(
                email=email,
                password=None,
                first_name=first_name,
                last_name=last_name,
                avatar=safe_avatar,
                role=User.ROLE_CUSTOMER,
                is_verified=True,
            )
            created = True

        login(request, user, backend='apps.users.backends.EmailAuthBackend')
        token = generate_user_token(user)
        user_data = UserSerializer(user).data
        user_data['token'] = token

        message = (
            "Account created with Google! Welcome to Kawaii Subete."
            if created
            else f"Welcome back, {user.first_name or user.email}!"
        )
        return Response({
            "success": True,
            "created": created,
            "message": message,
            "user": user_data,
            "token": token,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


# ============================================================
# Custom Roles & Permissions Management (RBAC)
# ============================================================

class PermissionCatalogView(APIView):
    """Return the full structured permission catalog for Role Management UI."""
    permission_classes = [HasAnyAdminPermission]

    def get(self, request):
        return Response({
            "catalog": PERMISSION_CATALOG,
            "total_permissions": len(ALL_PERMISSION_CODES),
        })


class CustomRoleListCreateView(generics.ListCreateAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {
        'GET': 'roles.view',
        'POST': 'roles.create',
    }
    queryset = CustomRole.objects.all().prefetch_related('users')
    serializer_class = CustomRoleSerializer
    pagination_class = None

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class CustomRoleDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {
        'GET': 'roles.view',
        'PATCH': 'roles.edit',
        'PUT': 'roles.edit',
        'DELETE': 'roles.delete',
    }
    queryset = CustomRole.objects.all().prefetch_related('users')
    serializer_class = CustomRoleSerializer
    lookup_field = 'id'

    def perform_destroy(self, instance):
        # Remove non-superuser users assigned to this role so they cannot log in after role deletion
        instance.users.filter(is_superuser=False).delete()
        instance.delete()


class RoleInviteListCreateView(generics.ListCreateAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {
        'GET': 'roles.view',
        'POST': 'roles.invite',
    }
    queryset = RoleInvite.objects.all().select_related('custom_role', 'invited_by')
    serializer_class = RoleInviteSerializer
    pagination_class = None

    def create(self, request, *args, **kwargs):
        email = (request.data.get('email') or '').strip().lower()
        if not email:
            return Response({"error": "Email address is required."}, status=status.HTTP_400_BAD_REQUEST)

        custom_role_id = request.data.get('custom_role')
        custom_role = None
        if custom_role_id:
            custom_role = CustomRole.objects.filter(id=custom_role_id).first()
            if not custom_role:
                return Response({"error": "Selected custom role not found."}, status=status.HTTP_404_NOT_FOUND)

        permissions_list = sanitize_permissions(request.data.get('permissions', []))
        if not custom_role and not permissions_list:
            return Response(
                {"error": "Select at least one permission or a custom role."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        token = secrets.token_urlsafe(32)
        expires_at = timezone.now() + timedelta(days=7)

        invite = RoleInvite.objects.create(
            email=email,
            token=token,
            custom_role=custom_role,
            permissions=permissions_list,
            invited_by=request.user,
            expires_at=expires_at,
        )
        serializer = self.get_serializer(invite)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class RoleInviteDetailView(generics.DestroyAPIView):
    permission_classes = [HasModulePermission]
    required_permission = 'roles.delete'
    queryset = RoleInvite.objects.all()
    lookup_field = 'id'


class RoleInviteValidateView(APIView):
    """Validate an invite token publicly so the accept-invite screen can show email & role info."""
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        token = (request.query_params.get('token') or '').strip()
        if not token:
            return Response({"error": "Invite token is required."}, status=status.HTTP_400_BAD_REQUEST)

        invite = RoleInvite.objects.filter(token=token).select_related('custom_role').first()
        if not invite or invite.is_used or invite.is_expired:
            return Response({"error": "This invite link is invalid or has expired."}, status=status.HTTP_404_NOT_FOUND)

        return Response({
            "valid": True,
            "email": invite.email,
            "custom_role_name": invite.custom_role.name if invite.custom_role else None,
            "permissions_count": len(invite.permissions or (invite.custom_role.permissions if invite.custom_role else [])),
            "expires_at": invite.expires_at,
        })


class RoleInviteAcceptView(APIView):
    """Accept a team invite: creates or updates the user with the invited custom role/permissions."""
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        token = (request.data.get('token') or '').strip()
        password = (request.data.get('password') or '').strip()
        first_name = (request.data.get('first_name') or '').strip()
        last_name = (request.data.get('last_name') or '').strip()

        if not token:
            return Response({"error": "Invite token is required."}, status=status.HTTP_400_BAD_REQUEST)

        invite = RoleInvite.objects.filter(token=token).select_related('custom_role').first()
        if not invite or invite.is_used or invite.is_expired:
            return Response({"error": "This invite link is invalid or has expired."}, status=status.HTTP_400_BAD_REQUEST)

        user = User.objects.filter(email__iexact=invite.email).first()
        if user:
            if not user.is_active:
                return Response({"error": "This account is deactivated."}, status=status.HTTP_403_FORBIDDEN)
            if user.is_admin_role:
                return Response({"error": "Admin accounts cannot be downgraded via invite."}, status=status.HTTP_400_BAD_REQUEST)
            user.role = User.ROLE_STAFF
            user.custom_role = invite.custom_role
            user.extra_permissions = invite.permissions or []
            user.is_verified = True
            if first_name and not user.first_name:
                user.first_name = first_name
            if last_name and not user.last_name:
                user.last_name = last_name
            user.save()
        else:
            if not password or len(password) < 8:
                return Response(
                    {"error": "Password must be at least 8 characters long."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            user = User.objects.create_user(
                email=invite.email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                role=User.ROLE_STAFF,
                custom_role=invite.custom_role,
                extra_permissions=invite.permissions or [],
                is_verified=True,
            )

        invite.is_used = True
        invite.accepted_at = timezone.now()
        invite.save(update_fields=['is_used', 'accepted_at'])

        login(request, user, backend='apps.users.backends.EmailAuthBackend')
        auth_token = generate_user_token(user)
        user_data = UserSerializer(user).data
        user_data['token'] = auth_token

        return Response({
            "success": True,
            "message": "Invite accepted! Welcome to Kawaii Subete Admin.",
            "user": user_data,
            "token": auth_token,
        }, status=status.HTTP_200_OK)

