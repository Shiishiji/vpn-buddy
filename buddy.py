#!/usr/bin/env python3
"""NetworkManager bridge. Stdout carries JSON status, never VPN credentials."""

import argparse
import json
import os
from pathlib import Path
import pwd
import re
import resource
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit

from keepassxc import KeePassError, open_client


STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "vpn-buddy"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
PROVIDERS = ("networkmanager", "keepassxc", "secretservice", "1password")
OPENVPN = "org.freedesktop.NetworkManager.openvpn"
DEFAULT = {"provider": "networkmanager", "reference": ""}
MAX_CONFIG = 2 * 1024 * 1024


class BuddyError(Exception):
    """A fixed error key safe to display in the widget."""


def command(args, error, *, timeout=15, pass_fds=()):
    try:
        result = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, pass_fds=pass_fds, timeout=timeout,
            env={**os.environ, "LC_ALL": "C.UTF-8", "NO_COLOR": "1"},
        )
    except FileNotFoundError:
        raise BuddyError(f"missing.{args[0]}") from None
    except subprocess.TimeoutExpired:
        raise BuddyError("timeout") from None
    if result.returncode:
        raise BuddyError(error)
    return result.stdout


def nm(*args, error="networkmanager", **kwargs):
    return command(["nmcli", *args], error, **kwargs).decode()


def read_json(path, default):
    try:
        with path.open("rb") as file:
            data = file.read(8193)
        if len(data) > 8192:
            raise ValueError
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except FileNotFoundError:
        return default
    except (ValueError, OSError):
        raise BuddyError("state") from None


def write_json(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        try:
            json.dump(data, file)
            file.flush()
            os.replace(file.name, path)
        finally:
            Path(file.name).unlink(missing_ok=True)


def profile_path(uuid):
    if not re.fullmatch(UUID, uuid):
        raise BuddyError("profile")
    return STATE / "profiles" / f"{uuid}.json"


def settings(uuid):
    data = read_json(profile_path(uuid), DEFAULT)
    try:
        return validate_settings(data["provider"], data["reference"])
    except (KeyError, BuddyError):
        raise BuddyError("state") from None


def validate_settings(provider, reference):
    if not isinstance(provider, str) or not isinstance(reference, str):
        raise BuddyError("reference")
    if provider == "networkmanager":
        return DEFAULT
    if len(reference) > 1024 or any(not char.isprintable() for char in reference):
        raise BuddyError("reference")
    if provider == "keepassxc":
        try:
            parsed = urlsplit(reference)
            valid = parsed.scheme in ("https", "http") and parsed.hostname and not parsed.username
        except ValueError:
            valid = False
        if not valid:
            raise BuddyError("reference")
    if provider == "1password" and not re.fullmatch(r"op://[^/?#]+/[^/?#]+/(?:[^/?#]+/)?[^/?#]+", reference):
        raise BuddyError("reference")
    if provider not in ("keepassxc", "secretservice", "1password"):
        raise BuddyError("reference")
    return {"provider": provider, "reference": reference if provider != "secretservice" else ""}


def list_profiles():
    rows = nm("-t", "--escape", "no", "-f", "UUID,TYPE,NAME", "connection", "show")
    active = nm("-t", "-f", "UUID,STATE", "connection", "show", "--active")
    states = dict(line.split(":", 1) for line in active.split("\n") if ":" in line)
    profiles = []
    for row in rows.split("\n"):
        fields = row.split(":", 2)
        if len(fields) != 3:
            continue
        uuid, kind, name = fields
        if kind not in ("vpn", "wireguard") or not re.fullmatch(UUID, uuid):
            continue
        service = (nm("-g", "vpn.service-type", "connection", "show", "uuid", uuid).strip()
                   if kind == "vpn" else "")
        try:
            data = settings(uuid) if service == OPENVPN else DEFAULT
        except BuddyError:
            data = {**DEFAULT, "provider": "invalid"}
        state = states.get(uuid, "disconnected")
        profiles.append({
            "uuid": uuid, "name": "".join(c if c.isprintable() else " " for c in name)[:160],
            "backend": service.rsplit(".", 1)[-1][:32] if service else kind,
            "state": state, "openvpn": service == OPENVPN, **data,
        })
    return sorted(profiles, key=lambda profile: profile["name"].casefold())[:256]


def get_type(uuid):
    profile_path(uuid)
    kind = nm("-g", "connection.type", "connection", "show", "uuid", uuid,
              error="profile").strip()
    if kind == "wireguard":
        return kind
    if kind == "vpn":
        return nm("-g", "vpn.service-type", "connection", "show", "uuid", uuid).strip()
    raise BuddyError("profile")


def password_flags(uuid):
    data = nm("-g", "vpn.data", "connection", "show", "uuid", uuid)
    match = re.search(r"(?:^|,\s*)password-flags\s*=\s*(\d+)(?:,|\s*$)", data)
    return int(match[1]) if match else 0


def import_ovpn(location):
    if location.startswith("file:"):
        uri = urlsplit(location)
        if uri.netloc not in ("", "localhost") or uri.query or uri.fragment:
            raise BuddyError("file")
        location = unquote(uri.path)
    source = Path(location).expanduser().absolute()
    if source.suffix.lower() != ".ovpn" or not source.is_file():
        raise BuddyError("file")
    with source.open("rb") as file:
        data = file.read(MAX_CONFIG + 1)
    if not data or len(data) > MAX_CONFIG:
        raise BuddyError("file")

    # The OpenVPN importer names extracted keys after the input basename.
    # Give embedded material a unique basename, keeping relative paths intact.
    if re.search(rb"(?im)^[ \t]*<(?!/?connection\b)[a-z][\w-]*>", data):
        try:
            staged = tempfile.NamedTemporaryFile(prefix="vpn-buddy-", suffix=".ovpn", dir=source.parent)
        except PermissionError:
            raise BuddyError("import_directory") from None
        with staged:
            staged.write(data)
            staged.flush()
            return import_profile(staged.name, source.stem)
    return import_profile(str(source), source.stem)


def import_profile(file, name):
    output = nm("connection", "import", "--temporary", "type", "openvpn", "file", file,
                error="import")
    match = re.search(rf"\(({UUID})\) successfully added\.\s*$", output)
    if not match:
        raise BuddyError("import")
    uuid = match[1]
    try:
        # A newly imported auth-user-pass profile has no saved password.
        extra = ("+vpn.data", "password-flags=2") if password_flags(uuid) == 1 else ()
        nm("connection", "modify", "uuid", uuid, "connection.id", name,
           "connection.permissions", f"user:{pwd.getpwuid(os.getuid()).pw_name}",
           "connection.autoconnect", "no", *extra,
           error="import")
    except BuddyError:
        nm("connection", "delete", "uuid", uuid, error="import_cleanup")
        raise
    return {"uuid": uuid}


def fetch_secret(uuid, data):
    if data["provider"] == "keepassxc":
        association = read_json(STATE / "keepassxc.json", None)
        if not association or set(association) != {"id", "key"}:
            raise BuddyError("keepass_pair")
        with open_client() as keepass:
            return keepass.lookup(association, data["reference"])
    if data["provider"] == "secretservice":
        return command(["secret-tool", "lookup", "service", "vpn-buddy", "profile", uuid],
                       "secretservice", timeout=60)
    return command(["op", "read", "--no-newline", data["reference"]], "1password", timeout=90)


def password_file(value):
    if len(value) > 8192 or b"\0" in value or b"\r" in value or b"\n" in value:
        raise BuddyError("secret_format")
    value.decode("utf-8")
    # nmcli decodes octal escapes; this preserves spaces, colons and backslashes.
    return ("vpn.secrets.password:" + "".join(f"\\{byte:03o}" for byte in value) + "\n").encode("ascii")


def activate(uuid, data):
    args = ("--wait", "65", "connection", "up", "uuid", uuid)
    if data["provider"] == "networkmanager":
        nm(*args, error="connect", timeout=75)
        return
    # A saved password can win over passwd-file. Require the NM "always ask"
    # flag for external providers; do not modify an existing profile silently.
    if password_flags(uuid) != 2:
        raise BuddyError("password_flags")
    password = fetch_secret(uuid, data)
    if not password:
        raise BuddyError("empty_secret")
    with os.fdopen(os.memfd_create("vpn-buddy"), "w+b") as file:
        file.write(password_file(password))
        file.seek(0)
        fd = file.fileno()
        nm(*args, "passwd-file", f"/proc/self/fd/{fd}", error="connect", timeout=75,
           pass_fds=(fd,))


def main(args):
    if args.action == "list":
        return {"profiles": list_profiles()}
    if args.action == "import":
        return import_ovpn(args.file)
    if args.action == "pair":
        with open_client() as keepass:
            write_json(STATE / "keepassxc.json", keepass.associate())
        return {}
    kind = get_type(args.uuid)
    if args.action == "configure":
        if kind != OPENVPN:
            raise BuddyError("profile")
        data = validate_settings(args.provider, args.reference)
        write_json(profile_path(args.uuid), data)
    elif args.action == "down":
        nm("--wait", "20", "connection", "down", "uuid", args.uuid, error="disconnect", timeout=25)
    else:
        activate(args.uuid, settings(args.uuid) if kind == OPENVPN else DEFAULT)
    return {}


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "pair"):
        actions.add_parser(name)
    actions.add_parser("import").add_argument("file")
    for name in ("up", "down", "configure"):
        action = actions.add_parser(name)
        action.add_argument("uuid")
    action.add_argument("provider", choices=PROVIDERS)
    action.add_argument("reference", nargs="?", default="")
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        print(json.dumps({"ok": True, **main(args)}))
    except (BuddyError, KeePassError) as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1
    except (OSError, ValueError):
        print(json.dumps({"ok": False, "error": "local"}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli())
