import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tira.vbox_vm import VBoxCommandError, create_vm


class TestProvisioningValidation(unittest.TestCase):
    @patch("tira.vbox_vm.vm_exists")
    def test_invalid_provisioning_never_checks_or_deletes_existing_vm(self, vm_exists):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "provision.sh"
            script.write_text("echo ok")
            for arguments in (
                {"provision_script": str(script), "guest_user": "user"},
                {"provision_script": str(script), "guest_password": "password"},
                {"provision_script": str(script / "missing"), "guest_user": "user", "guest_password": "password"},
            ):
                with self.subTest(arguments=arguments), self.assertRaises(VBoxCommandError):
                    create_vm("worker", force=True, **arguments)
        vm_exists.assert_not_called()
