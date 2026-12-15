import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import buddy
import network


UUID = "12345678-1234-1234-1234-123456789abc"
BETA = "22345678-1234-1234-1234-123456789abc"
EXTRA = "32345678-1234-1234-1234-123456789abc"


class BuddyTests(unittest.TestCase):
    def test_profile_names_keep_colons_and_look_like_plain_text(self):
        malicious_name = '<img src="https://example.invalid/x">: demo'
        with patch.object(buddy, "nm", side_effect=[
            f"{UUID}:vpn:{malicious_name}\n", f"{UUID}:activated\n", buddy.OPENVPN,
        ]), patch.object(buddy, "settings", return_value=buddy.DEFAULT), \
             patch.object(buddy, "order_ranks", return_value={}):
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
        self.assertIn('text: root.removalTarget ? strings.t("deletePrompt").arg(root.removalTarget.name)', widget)

    def test_move_persists_order_by_uuid_and_appends_new_profiles(self):
        profiles = {UUID: "Alpha", BETA: "Beta"}

        def fake_nm(*args, **kwargs):
            if "--active" in args:
                return ""
            self.assertIn("UUID,TYPE,NAME", args)
            return "".join(f"{uuid}:wireguard:{name}\n" for uuid, name in profiles.items())

        with tempfile.TemporaryDirectory() as directory, patch.object(buddy, "STATE", Path(directory)), \
             patch.object(buddy, "nm", side_effect=fake_nm):
            move = argparse.Namespace(action="move", uuid=BETA, direction="up")
            buddy.main(move)
            buddy.main(move)  # Already first.
            profiles[BETA] = "Renamed"
            profiles[EXTRA] = "Aardvark"
            self.assertEqual([p["uuid"] for p in buddy.main(argparse.Namespace(action="list"))["profiles"]],
                             [BETA, UUID, EXTRA])
            del profiles[UUID]
            move.direction = "down"
            buddy.main(move)
            self.assertEqual(buddy.order_ranks(), {EXTRA: 0, BETA: 1})

    def test_delete_uses_uuid_and_only_clears_settings_after_success(self):
        args = argparse.Namespace(action="delete", uuid=UUID)
        with tempfile.TemporaryDirectory() as directory, patch.object(buddy, "STATE", Path(directory)):
            path = buddy.profile_path(UUID)
            buddy.write_json(path, buddy.DEFAULT)
            with patch.object(buddy, "nm", side_effect=["wireguard", buddy.BuddyError("delete")]):
                with self.assertRaisesRegex(buddy.BuddyError, "^delete$"):
                    buddy.main(args)
            self.assertTrue(path.exists())
            with patch.object(buddy, "nm", side_effect=["wireguard", ""]) as nm:
                buddy.main(args)
                nm.assert_called_with("--wait", "20", "connection", "delete", "uuid", UUID,
                                      error="delete", timeout=25)
            self.assertFalse(path.exists())

    def test_delete_rejects_non_vpn_networkmanager_profiles(self):
        args = argparse.Namespace(action="delete", uuid=UUID)
        with tempfile.TemporaryDirectory() as directory, patch.object(buddy, "STATE", Path(directory)), \
             patch.object(buddy, "nm", return_value="802-11-wireless\n") as nm:
            with self.assertRaisesRegex(buddy.BuddyError, "^profile$"):
                buddy.main(args)
            nm.assert_called_once()

    def test_details_use_active_tunnel_address_and_only_include_selected_fields(self):
        routes = {"ipv4": {"device": "wlp6s0", "gateway": "192.0.2.1"}}
        with patch.object(buddy, "nm", side_effect=[
            "vpn\n", buddy.OPENVPN, f"{UUID}\n",
            "GENERAL.IP-IFACE:wlp6s0\nIP4.ADDRESS[1]:198.51.100.8/30\n"
            "IP4.DNS[1]:198.51.100.1\nIP6.DNS[1]:2001:db8::1\n"
            "IP4.ROUTE[1]:dst = 198.51.100.0/24, nh = 0.0.0.0\nVPN.CFG:ignored\n",
            "connection-type = password, remote = vpn.example.invalid:443, password-flags = 2\n",
        ]), patch.object(network, "ip_json", return_value=[
            {"ifname": "tun0", "addr_info": [{"local": "198.51.100.8"}]},
        ]), patch.object(buddy, "public_routes", return_value=routes):
            details = buddy.vpn_details(UUID)["details"]
        self.assertEqual(details["interface"], "tun0")
        self.assertEqual(details["endpoint"], "vpn.example.invalid:443")
        self.assertEqual(details["dns"], ["198.51.100.1", "2001:db8::1"])
        self.assertEqual(details["publicRoutes"], routes)
        self.assertNotIn("ignored", str(details))

    def test_https_probe_distinguishes_dns_failure_from_http_response(self):
        for returncode, output, kind, status in ((6, "000", "dns", 0), (0, "204", "http", 204)):
            reply = subprocess.CompletedProcess([], returncode, stdout=output)
            with patch.object(network.subprocess, "run", return_value=reply) as run:
                result = network.probe(network.PROBES[0])
            self.assertEqual((result["result"], result["status"]), (kind, status))
            self.assertIn("cloudflare-dns.com:443:1.1.1.1", run.call_args.args[0])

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
