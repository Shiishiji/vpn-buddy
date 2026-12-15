import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import buddy


UUID = "12345678-1234-1234-1234-123456789abc"


class BuddyTests(unittest.TestCase):
    def test_profile_names_keep_colons_and_look_like_plain_text(self):
        malicious_name = '<img src="https://example.invalid/x">: demo'
        with patch.object(buddy, "nm", side_effect=[
            f"{UUID}:vpn:{malicious_name}\n", f"{UUID}:activated\n", buddy.OPENVPN,
        ]), patch.object(buddy, "settings", return_value=buddy.DEFAULT):
            profile, = buddy.list_profiles()

        self.assertEqual(profile["uuid"], UUID)
        self.assertEqual(profile["name"], malicious_name)
        self.assertEqual(profile["state"], "activated")
        # Profile names enter the widget only through its plain-text label.
        widget = Path(buddy.__file__).with_name("BarWidget.qml").read_text()
        self.assertIn("component Label: Text {\n    textFormat: Text.PlainText", widget)
        self.assertEqual(widget.count("row.modelData.name"), 1)
        self.assertIn("Label {\n                Layout.fillWidth: true\n"
                      "                elide: Text.ElideRight\n"
                      "                text: row.modelData.name", widget)

    def test_saved_password_is_rejected_before_provider_access(self):
        data = buddy.validate_settings("1password", "op://Work/VPN/password")
        with patch.object(buddy, "nm", return_value="connection-type = password, password-flags = 0\n"), \
             patch.object(buddy, "fetch_secret") as fetch:
            with self.assertRaisesRegex(buddy.BuddyError, "^password_flags$"):
                buddy.activate(UUID, data)
            fetch.assert_not_called()

    def test_password_is_only_passed_through_inherited_memfd(self):
        password = " a:b\\ż ".encode()
        data = buddy.validate_settings("secretservice", "")

        def fake_nm(*args, **kwargs):
            inherited, = kwargs["pass_fds"]
            self.assertEqual(args[-2:], ("passwd-file", f"/proc/self/fd/{inherited}"))
            self.assertEqual(subprocess.check_output(
                ["cat", args[-1]], pass_fds=(inherited,),
            ), b"vpn.secrets.password:\\040\\141\\072\\142\\134\\305\\274\\040\n")

        with patch.object(buddy, "password_flags", return_value=2), \
             patch.object(buddy, "fetch_secret", return_value=password), \
             patch.object(buddy, "nm", side_effect=fake_nm):
            buddy.activate(UUID, data)

    def test_provider_settings_are_private_and_replaced(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(buddy, "STATE", Path(directory)):
            path = buddy.profile_path(UUID)
            for data in (buddy.validate_settings("keepassxc", "https://work-vpn.example.invalid"),
                         buddy.DEFAULT):
                buddy.write_json(path, data)
                self.assertEqual(buddy.settings(UUID), data)
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_inline_import_keeps_relative_paths_but_uses_unique_basename(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "work profile.ovpn"
            original = b"client\n<ca>\nCA DATA\n</ca>\nkey keys/client.key\n"
            source.write_bytes(original)
            staged_paths = set()

            def import_profile(file, name):
                staged = Path(file)
                self.assertEqual(staged.parent, source.parent)
                self.assertNotEqual(staged, source)
                self.assertEqual(staged.read_bytes(), original)
                self.assertEqual(name, source.stem)
                staged_paths.add(staged)

            with patch.object(buddy, "import_profile", side_effect=import_profile):
                buddy.import_ovpn(source.as_uri())
                buddy.import_ovpn(source.as_uri())

            self.assertEqual(len(staged_paths), 2)
            self.assertFalse(any(path.exists() for path in staged_paths))
            self.assertEqual(source.read_bytes(), original)
