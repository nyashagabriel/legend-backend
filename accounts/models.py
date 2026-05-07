"""
accounts/models.py
==================
Custom auth layer — maps directly to fees_legend.users / sessions / profiles.

Design decisions:
  - Extends AbstractBaseUser so Django's password hashing (PBKDF2/bcrypt)
    replaces the pgcrypto crypt() from the SQL schema.  Passwords are no
    longer stored/verified in Postgres — the ORM owns them.
  - Sessions are our own table (device_id, 7-day expiry) rather than Django's
    contrib.sessions, because device-locked session semantics are required.
  - Profile is a strict 1:1 created atomically in UserManager.create_user().
"""

import uuid
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager
from django.db import models
from core.models import UUIDModel


# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------
class UserManager(BaseUserManager):

    def create_user(self, username: str, password: str, email: str = None, **extra):
        if len(username.strip()) < 3:
            raise ValueError('Username must be at least 3 characters.')
        if len(password) < 8:
            raise ValueError('Password must be at least 8 characters.')
        user = self.model(
            username=username.strip().lower(),
            email=self.normalize_email(email) if email else None,
            **extra,
        )
        user.set_password(password)
        user.save(using=self._db)
        # Atomic profile creation mirrors register_user() stored procedure
        Profile.objects.create(user=user, full_name=username)
        return user

    def create_superuser(self, username: str, password: str, email: str = None, **extra):
        extra['is_superadmin'] = True
        return self.create_user(username, password, email, **extra)


class User(AbstractBaseUser, UUIDModel):
    username              = models.TextField(unique=True)
    email                 = models.EmailField(unique=True, null=True, blank=True)
    is_superadmin         = models.BooleanField(default=False)
    password_last_changed = models.DateTimeField(auto_now_add=True)
    password_expires_at   = models.DateTimeField(null=True, blank=True)
    created_at            = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD  = 'username'
    REQUIRED_FIELDS = []

    objects = UserManager()

    # Django admin / DRF compatibility shims
    @property
    def is_staff(self) -> bool:
        return self.is_superadmin

    @property
    def is_active(self) -> bool:
        return True

    def has_perm(self, perm, obj=None) -> bool:
        return self.is_superadmin

    def has_module_perms(self, app_label) -> bool:
        return self.is_superadmin

    def is_password_expired(self) -> bool:
        from django.utils import timezone
        return (
            self.password_expires_at is not None
            and self.password_expires_at < timezone.now()
        )

    class Meta:
        db_table = 'fl_users'

    def __str__(self):
        return self.username


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------
class Session(models.Model):
    """
    Custom session table that supports device-locked tokens.
    One active session per (user, device_id) — login deletes the prior one.
    """
    token      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user       = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sessions')
    device_id  = models.TextField(null=True, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'fl_sessions'
        indexes  = [
            models.Index(fields=['user']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self):
        return f'Session({self.user_id}, device={self.device_id})'


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------
class Profile(models.Model):
    user       = models.OneToOneField(User, on_delete=models.CASCADE, primary_key=True, related_name='profile')
    full_name  = models.TextField(default='')
    avatar_url = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'fl_profiles'

    def __str__(self):
        return self.full_name or str(self.user_id)