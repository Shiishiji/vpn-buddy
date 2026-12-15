"""Local route diagnostics and explicitly requested HTTPS reachability checks."""

from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import time


PROBES = (
    ("Cloudflare · 1.1.1.1", "https://cloudflare-dns.com/",
     ("--resolve", "cloudflare-dns.com:443:1.1.1.1")),
    ("Google", "https://connectivitycheck.gstatic.com/generate_204", ()),
    ("Quad9", "https://www.quad9.net/", ()),
)


def ip_json(*args):
    try:
        result = subprocess.run(
            ["ip", "-j", *args], stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=3, check=True,
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def public_routes():
    routes = {}
    for family, destination in (("ipv4", "1.1.1.1"), ("ipv6", "2606:4700:4700::1111")):
        route = next(iter(ip_json("route", "get", destination)), {})
        routes[family] = {"device": route.get("dev", ""), "gateway": route.get("gateway", "")}
    return routes


def tunnel_interface(addresses, fallback):
    assigned = {address.split("/", 1)[0] for address in addresses}
    for device in ip_json("address", "show"):
        if any(address.get("local") in assigned for address in device.get("addr_info", [])):
            return device["ifname"]
    return fallback


def probe(target):
    name, url, options = target
    start = time.monotonic()
    try:
        reply = subprocess.run(
            ["curl", "-q", "--noproxy", "*", "--proto", "=https", "--silent", "--head",
             "--output", "/dev/null", "--connect-timeout", "4", "--max-time", "7",
             "--write-out", "%{http_code}", *options, url],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8,
        )
        code = reply.returncode
        status = int(reply.stdout) if reply.stdout.isascii() and reply.stdout.isdigit() else 0
    except subprocess.TimeoutExpired:
        code, status = 28, 0
    except OSError:
        return {"name": name, "result": "unavailable", "status": 0, "ms": 0}
    result = {
        0: "http", 6: "dns", 7: "connect", 28: "timeout",
        35: "tls", 51: "tls", 60: "tls", 77: "tls",
    }.get(code, "failed")
    return {"name": name, "result": result, "status": status, "ms": round((time.monotonic() - start) * 1000)}


def test_network():
    routes = public_routes()
    with ThreadPoolExecutor(max_workers=len(PROBES)) as executor:
        checks = list(executor.map(probe, PROBES))
    return {"network": {"routes": routes, "checks": checks}}
