#!/usr/bin/env python3
"""NetworkManager bridge. Stdout carries JSON status, never VPN credentials."""

import argparse
import fcntl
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
from network import public_routes, test_network, tunnel_interface


STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "vpn-buddy"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
PROVIDERS = ("networkmanager", "keepassxc", "secretservice", "1password")
OPENVPN = "org.freedesktop.NetworkManager.openvpn"
DEFAULT = {"provider": "networkmanager", "reference": ""}
MAX_CONFIG = 2 * 1024 * 1024
MAX_PROFILES = 256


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


def read_json(path, default, *, limit=8192):
    try:
        with path.open("rb") as file:
            data = file.read(limit + 1)
        if len(data) > limit:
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


def order_ranks():
    try:
        order = read_json(STATE / "order.json", {}, limit=MAX_PROFILES * 40 + 64).get("order", [])
    except BuddyError:
        return {}
    if not isinstance(order, list):
        return {}
    uuids = (uuid for uuid in order[:MAX_PROFILES]
             if isinstance(uuid, str) and re.fullmatch(UUID, uuid))
    return {uuid: index for index, uuid in enumerate(dict.fromkeys(uuids))}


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
    ranks = order_ranks()
    return sorted(profiles, key=lambda profile: (
        ranks.get(profile["uuid"], MAX_PROFILES), profile["name"].casefold(), profile["uuid"],
    ))[:MAX_PROFILES]


def move_profile(uuid, direction):
    profile_path(uuid)
    order = [profile["uuid"] for profile in list_profiles()]
    if uuid not in order:
        raise BuddyError("profile")
    current = order.index(uuid)
    target = current + (-1 if direction == "up" else 1)
    if 0 <= target < len(order):
        order[current], order[target] = order[target], order[current]
        write_json(STATE / "order.json", {"order": order})


def get_type(uuid):
    profile_path(uuid)
    kind = nm("-g", "connection.type", "connection", "show", "uuid", uuid,
              error="profile").strip()
    if kind == "wireguard":
        return kind
    if kind == "vpn":
        return nm("-g", "vpn.service-type", "connection", "show", "uuid", uuid).strip()
    raise BuddyError("profile")


def vpn_details(uuid):
    kind = get_type(uuid)
    fields = (
        "GENERAL.IP-IFACE",
        "IP4.ADDRESS", "IP4.GATEWAY", "IP4.ROUTE", "IP4.DNS", "IP4.DOMAIN",
        "IP6.ADDRESS", "IP6.GATEWAY", "IP6.ROUTE", "IP6.DNS", "IP6.DOMAIN",
    )
    if uuid not in nm("-t", "-f", "UUID", "connection", "show", "--active").splitlines():
        return {"details": {"active": False}}
    output = nm("-t", "--escape", "no", "-f", ",".join(fields), "connection",
                "show", "--active", "uuid", uuid, error="details")
    values = {}
    for line in output.splitlines():
        key, separator, value = line.partition(":")
        key = key.split("[", 1)[0]
        if separator and key in fields and value and value != "--":
            group = values.setdefault(key, [])
            if len(group) < 64:
                group.append("".join(c if c.isprintable() else " " for c in value)[:240])
    addresses = values.get("IP4.ADDRESS", []) + values.get("IP6.ADDRESS", [])
    endpoint = ""
    if kind == OPENVPN:
        config = nm("-t", "--escape", "no", "-g", "vpn.data", "connection", "show", "uuid", uuid)
        remote = re.search(r"(?:^|,\s*)remote\s*=\s*(.+?)(?=,\s*[\w-]+\s*=|\s*$)", config)
        if remote:
            endpoint = "".join(c if c.isprintable() else " " for c in remote[1])[:240]
    return {"details": {
        "active": True,
        "interface": tunnel_interface(addresses, next(iter(values.get("GENERAL.IP-IFACE", [])), "")),
        "endpoint": endpoint,
        "addresses": addresses,
        "gateway": values.get("IP4.GATEWAY", []) + values.get("IP6.GATEWAY", []),
        "dns": values.get("IP4.DNS", []) + values.get("IP6.DNS", []),
        "domains": values.get("IP4.DOMAIN", []) + values.get("IP6.DOMAIN", []),
        "routes": values.get("IP4.ROUTE", []) + values.get("IP6.ROUTE", []),
        "publicRoutes": public_routes(),
    }}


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


def manage_profile(args):
    # Widgets on different screens may edit the same list at the same time.
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / ".profiles.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "move":
            move_profile(args.uuid, args.direction)
        elif args.action == "delete":
            get_type(args.uuid)
            nm("--wait", "20", "connection", "delete", "uuid", args.uuid, error="delete", timeout=25)
            try:
                profile_path(args.uuid).unlink(missing_ok=True)
            except OSError:
                return {"warning": "delete_cleanup"}
        else:
            if get_type(args.uuid) != OPENVPN:
                raise BuddyError("profile")
            data = validate_settings(args.provider, args.reference)
            write_json(profile_path(args.uuid), data)
    return {}


def main(args):
    if args.action == "list":
        return {"profiles": list_profiles()}
    if args.action == "import":
        return import_ovpn(args.file)
    if args.action == "details":
        return vpn_details(args.uuid)
    if args.action == "test-network":
        return test_network()
    if args.action == "pair":
        with open_client() as keepass:
            write_json(STATE / "keepassxc.json", keepass.associate())
        return {}
    if args.action in ("move", "delete", "configure"):
        return manage_profile(args)
    kind = get_type(args.uuid)
    if args.action == "down":
        nm("--wait", "20", "connection", "down", "uuid", args.uuid, error="disconnect", timeout=25)
    else:
        activate(args.uuid, settings(args.uuid) if kind == OPENVPN else DEFAULT)
    return {}


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "pair", "test-network"):
        actions.add_parser(name)
    actions.add_parser("import").add_argument("file")
    for name in ("up", "down", "delete", "details"):
        actions.add_parser(name).add_argument("uuid")
    move = actions.add_parser("move")
    move.add_argument("uuid")
    move.add_argument("direction", choices=("up", "down"))
    configure = actions.add_parser("configure")
    configure.add_argument("uuid")
    configure.add_argument("provider", choices=PROVIDERS)
    configure.add_argument("reference", nargs="?", default="")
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
