from rest_framework import serializers
from .models import User, AdminUser, CustomerUser, CustomerProfile, CustomRole, RoleInvite
from .rbac import sanitize_permissions


class CustomerProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomerProfile
        fields = ['loyalty_points', 'tier']


class CustomRoleSerializer(serializers.ModelSerializer):
    users_count = serializers.SerializerMethodField()

    class Meta:
        model = CustomRole
        fields = [
            'id',
            'name',
            'slug',
            'description',
            'permissions',
            'is_active',
            'users_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'slug', 'created_at', 'updated_at', 'users_count']

    def get_users_count(self, obj):
        return obj.users.count()

    def validate_permissions(self, value):
        return sanitize_permissions(value)


class RoleInviteSerializer(serializers.ModelSerializer):
    custom_role_name = serializers.CharField(source='custom_role.name', read_only=True)
    invited_by_email = serializers.CharField(source='invited_by.email', read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = RoleInvite
        fields = [
            'id',
            'email',
            'token',
            'custom_role',
            'custom_role_name',
            'permissions',
            'invited_by_email',
            'is_used',
            'is_expired',
            'accepted_at',
            'expires_at',
            'created_at',
        ]
        read_only_fields = [
            'id',
            'token',
            'is_used',
            'is_expired',
            'accepted_at',
            'expires_at',
            'created_at',
        ]


class UserSerializer(serializers.ModelSerializer):
    profile = CustomerProfileSerializer(source='customer_profile', read_only=True)
    custom_role_name = serializers.CharField(source='custom_role.name', read_only=True)
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'email',
            'first_name',
            'last_name',
            'phone',
            'avatar',
            'role',
            'custom_role',
            'custom_role_name',
            'extra_permissions',
            'permissions',
            'is_verified',
            'created_at',
            'profile',
        ]
        read_only_fields = ['id', 'created_at', 'permissions']

    def get_permissions(self, obj):
        return obj.get_effective_permissions()


class CustomerRegistrationSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    first_name = serializers.CharField(required=True)
    last_name = serializers.CharField(required=True)

    class Meta:
        model = CustomerUser
        fields = ['id', 'email', 'password', 'first_name', 'last_name', 'phone']

    def create(self, validated_data):
        user = CustomerUser.objects.create_user(
            email=validated_data['email'],
            password=validated_data['password'],
            first_name=validated_data.get('first_name', '').strip(),
            last_name=validated_data.get('last_name', '').strip(),
            phone=validated_data.get('phone', ''),
            role=User.ROLE_CUSTOMER,
        )
        return user


class AdminUserSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    first_name = serializers.CharField(required=True)
    last_name = serializers.CharField(required=True)

    class Meta:
        model = AdminUser
        fields = ['id', 'email', 'password', 'first_name', 'last_name', 'phone', 'role', 'is_staff']

    def create(self, validated_data):
        user = AdminUser.objects.create_user(
            email=validated_data['email'],
            password=validated_data['password'],
            first_name=validated_data.get('first_name', '').strip(),
            last_name=validated_data.get('last_name', '').strip(),
            phone=validated_data.get('phone', ''),
            role=User.ROLE_ADMIN,
            is_staff=True,
        )
        return user
