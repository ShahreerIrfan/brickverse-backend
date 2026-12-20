from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.text import slugify
import uuid

class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('The Email field must be set.')
        email = self.normalize_email(email)
        extra_fields.setdefault('role', User.ROLE_CUSTOMER)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', User.ROLE_ADMIN)

        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')

        return self.create_user(email, password, **extra_fields)


class AdminManager(UserManager):
    def get_queryset(self):
        return super().get_queryset().filter(role=User.ROLE_ADMIN)

    def create(self, **kwargs):
        kwargs.update({'role': User.ROLE_ADMIN, 'is_staff': True})
        return super().create(**kwargs)


class CustomerManager(UserManager):
    def get_queryset(self):
        return super().get_queryset().filter(role=User.ROLE_CUSTOMER)

    def create(self, **kwargs):
        kwargs.update({'role': User.ROLE_CUSTOMER, 'is_staff': False})
        return super().create(**kwargs)


class CustomRole(models.Model):
    """Reusable custom staff role with granular module permissions."""
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True, blank=True)
    description = models.CharField(max_length=255, blank=True)
    permissions = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        'User',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='created_custom_roles',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or f"role-{uuid.uuid4().hex[:6]}"
            slug = base
            idx = 1
            while CustomRole.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{idx}"
                idx += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({len(self.permissions or [])} perms)"


class User(AbstractUser):
    ROLE_ADMIN = 'admin'
    ROLE_CUSTOMER = 'customer'
    ROLE_STAFF = 'staff'
    ROLE_CHOICES = [
        (ROLE_ADMIN, 'Admin'),
        (ROLE_STAFF, 'Custom Role'),
        (ROLE_CUSTOMER, 'Customer'),
    ]

    username = None
    email = models.EmailField('email address', unique=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_CUSTOMER)
    custom_role = models.ForeignKey(
        CustomRole,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='users',
    )
    extra_permissions = models.JSONField(default=list, blank=True)
    phone = models.CharField(max_length=50, blank=True)
    avatar = models.CharField(max_length=255, blank=True)
    is_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    @property
    def is_admin_role(self):
        return self.role == self.ROLE_ADMIN or self.is_superuser

    @property
    def is_staff_role(self):
        return self.role == self.ROLE_STAFF

    @property
    def is_customer_role(self):
        return self.role == self.ROLE_CUSTOMER

    def get_effective_permissions(self) -> list[str]:
        """Return effective permission codes for this user."""
        if self.is_admin_role:
            from .rbac import ALL_PERMISSION_CODES
            return sorted(ALL_PERMISSION_CODES)
        if self.role != self.ROLE_STAFF:
            return []
        perms = set()
        if self.custom_role and self.custom_role.is_active:
            perms.update(self.custom_role.permissions or [])
        if self.extra_permissions:
            perms.update(self.extra_permissions)
        return sorted(perms)

    def has_perm_code(self, code: str) -> bool:
        """Check whether user has a specific granular RBAC permission code."""
        if not self.is_authenticated or not self.is_active:
            return False
        if self.is_admin_role:
            return True
        if self.role != self.ROLE_STAFF:
            return False
        if self.custom_role and self.custom_role.is_active and code in (self.custom_role.permissions or []):
            return True
        return code in (self.extra_permissions or [])

    def has_any_admin_permission(self) -> bool:
        if self.is_admin_role:
            return True
        return self.role == self.ROLE_STAFF and len(self.get_effective_permissions()) > 0

    def __str__(self):
        return f"{self.email} ({self.get_role_display()})"


class AdminUser(User):
    objects = AdminManager()

    class Meta:
        proxy = True
        verbose_name = 'Admin User'
        verbose_name_plural = 'Admin Users'

    def save(self, *args, **kwargs):
        self.role = User.ROLE_ADMIN
        self.is_staff = True
        super().save(*args, **kwargs)


class CustomerUser(User):
    objects = CustomerManager()

    class Meta:
        proxy = True
        verbose_name = 'Customer User'
        verbose_name_plural = 'Customer Users'

    def save(self, *args, **kwargs):
        self.role = User.ROLE_CUSTOMER
        super().save(*args, **kwargs)


class CustomerProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='customer_profile')
    loyalty_points = models.IntegerField(default=0)
    tier = models.CharField(max_length=50, default="Bronze")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Customer Profile for {self.user.email}"


class EmailOTP(models.Model):
    PURPOSE_SIGNUP = 'signup'
    PURPOSE_RESET_PASSWORD = 'reset_password'
    PURPOSE_CHOICES = [
        (PURPOSE_SIGNUP, 'Signup Verification'),
        (PURPOSE_RESET_PASSWORD, 'Password Reset'),
    ]

    email = models.EmailField(db_index=True)
    otp = models.CharField(max_length=6)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES, default=PURPOSE_SIGNUP)
    is_used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['email', 'purpose', 'is_used']),
        ]

    def __str__(self):
        return f"OTP for {self.email} ({self.purpose}) - {self.otp}"

    @property
    def is_expired(self):
        from django.utils import timezone
        return timezone.now() > self.expires_at


@receiver(post_save, sender=User)
def create_customer_profile(sender, instance, created, **kwargs):
    if created and instance.role == User.ROLE_CUSTOMER:
        CustomerProfile.objects.get_or_create(user=instance)


class RoleInvite(models.Model):
    """Invite link granting a custom role or custom permissions to a team member."""
    email = models.EmailField(db_index=True)
    token = models.CharField(max_length=64, unique=True, db_index=True)
    custom_role = models.ForeignKey(
        CustomRole,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='invites',
    )
    permissions = models.JSONField(default=list, blank=True)
    invited_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='sent_role_invites',
    )
    is_used = models.BooleanField(default=False)
    accepted_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_expired(self):
        from django.utils import timezone
        return timezone.now() > self.expires_at

    def __str__(self):
        return f"Invite for {self.email} ({'used' if self.is_used else 'pending'})"

