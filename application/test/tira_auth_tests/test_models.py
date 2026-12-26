from datetime import timedelta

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
