from datetime import timedelta
from importlib import import_module

from django.apps import apps
from django.db import IntegrityError
from django.test import TestCase
from django.utils import timezone

from tira_auth.models import Token, User, UserExternalID


class TestModels(TestCase):
    def setUp(self):
        self.user = User.objects.create()
        self.login = UserExternalID.objects.create(user=self.user, auth_provider="discourse", external_id="1")

    def test_token_key_is_not_stored(self):
        issued = Token.issue(login=self.login, name="k", scopes=["*"], expires_at=timezone.now() + timedelta(days=1))

        stored = Token.objects.get(hash=Token.digest(issued.key))

        self.assertEqual(self.user, stored.login.user)
        self.assertFalse(hasattr(stored, "key"))
        self.assertNotIn(issued.key, [str(value) for value in vars(stored).values()])

    def test_a_user_can_have_several_accounts(self):
        UserExternalID.objects.create(user=self.user, auth_provider="oidc", external_id="1")

        self.assertEqual(2, self.user.external_ids.count())

    def test_an_account_belongs_to_one_user(self):
        with self.assertRaises(IntegrityError):
            UserExternalID.objects.create(user=User.objects.create(), auth_provider="discourse", external_id="1")

    def test_the_migration_strips_other_groups_from_old_api_keys(self):
        expires_at = timezone.now() + timedelta(days=1)
        groups = ["admins", "staff", "tira_vm_a", "tira_org_webis", "tira_reviewer"]
        key = Token.issue(login=self.login, name="k", scopes=["tasks:read"], groups=groups, expires_at=expires_at)
        login = Token.issue(login=self.login, name="l", scopes=["*"], expires_at=expires_at)

        import_module("tira_auth.migrations.0002_strip_admin_groups_from_keys").strip_groups(apps, None)

        self.assertEqual(["tira_vm_a", "tira_org_webis", "tira_reviewer"], Token.objects.get(pk=key.pk).groups)
        self.assertIsNone(Token.objects.get(pk=login.pk).groups)
