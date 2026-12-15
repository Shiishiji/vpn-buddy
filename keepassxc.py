"""KeePassXC native messaging through the installed keepassxc-proxy."""

import base64
from contextlib import contextmanager
import ctypes
import json
import os
import select
import struct
import subprocess
import time


FRAME = struct.Struct("=I")
MAX_FRAME = 1024 * 1024
ERRORS = {
    "1": "keepass_locked",
    "6": "keepass_denied",
    "8": "keepass_pair",
    "15": "keepass_entry",
    "19": "keepass_denied",
}


class KeePassError(Exception):
    pass


def b64(value):
    return base64.b64encode(value).decode("ascii")


class Client:
    def __init__(self, process):
        self.process = process
        try:
            self.sodium = ctypes.CDLL("libsodium.so")
        except OSError:
            raise KeePassError("missing.libsodium") from None
        self.sodium.crypto_box_keypair.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        for operation in (self.sodium.crypto_box_easy, self.sodium.crypto_box_open_easy):
            operation.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ulonglong,
                                  ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p]
        self.public, self.private = self.keypair()
        self.client_id = b64(os.urandom(24))
        reply = self.exchange("change-public-keys", os.urandom(24), timeout=5,
                              publicKey=b64(self.public))
        self.peer = base64.b64decode(reply["publicKey"], validate=True)
        if len(self.peer) != 32:
            raise KeePassError("keepass_protocol")

    def keypair(self):
        public = ctypes.create_string_buffer(32)
        private = ctypes.create_string_buffer(32)
        if self.sodium.crypto_box_keypair(public, private) != 0:
            raise KeePassError("keepass_protocol")
        return public.raw, private.raw

    def exchange(self, action, nonce, timeout=90, **fields):
        message = json.dumps(dict(fields, action=action, nonce=b64(nonce),
                                  clientID=self.client_id)).encode()
        self.process.stdin.write(FRAME.pack(len(message)) + message)
        self.process.stdin.flush()
        deadline = time.monotonic() + timeout
        fd = self.process.stdout.fileno()

        def read_exact(size):
            data = bytearray()
            while len(data) < size:
                remaining = max(0, deadline - time.monotonic())
                if not select.select([fd], [], [], remaining)[0]:
                    raise KeePassError("keepass_timeout")
                chunk = os.read(fd, size - len(data))
                if not chunk:
                    raise KeePassError("keepass_unavailable")
                data.extend(chunk)
            return data

        expected = ((int.from_bytes(nonce, "little") + 1) % (1 << 192)).to_bytes(24, "little")
        while True:
            size, = FRAME.unpack(read_exact(FRAME.size))
            if not 0 < size <= MAX_FRAME:
                raise KeePassError("keepass_protocol")
            reply = json.loads(read_exact(size))
            if reply.get("action") != action:
                continue  # Ignore unsolicited database lock/unlock events.
            if "errorCode" in reply:
                raise KeePassError(ERRORS.get(str(reply["errorCode"]), "keepass_protocol"))
            if reply.get("nonce") != b64(expected):
                raise KeePassError("keepass_protocol")
            return reply

    def request(self, action, **fields):
        nonce = os.urandom(24)
        message = json.dumps(dict(fields, action=action)).encode()
        encrypted = ctypes.create_string_buffer(len(message) + 16)
        if self.sodium.crypto_box_easy(encrypted, message, len(message),
                                       nonce, self.peer, self.private) != 0:
            raise KeePassError("keepass_protocol")
        reply = self.exchange(action, nonce, message=b64(encrypted.raw), triggerUnlock="true")
        ciphertext = base64.b64decode(reply["message"], validate=True)
        response_nonce = base64.b64decode(reply["nonce"], validate=True)
        if len(ciphertext) < 16:
            raise KeePassError("keepass_protocol")
        plaintext = ctypes.create_string_buffer(len(ciphertext) - 16)
        if self.sodium.crypto_box_open_easy(plaintext, ciphertext, len(ciphertext),
                                            response_nonce, self.peer, self.private) != 0:
            raise KeePassError("keepass_protocol")
        result = json.loads(plaintext.raw)
        if str(result.get("success")).lower() != "true":
            raise KeePassError(ERRORS.get(str(result.get("errorCode")), "keepass_protocol"))
        return result

    def associate(self):
        key = b64(self.keypair()[0])
        reply = self.request("associate", key=b64(self.public), idKey=key)
        return {"id": reply["id"], "key": key}

    def lookup(self, association, url):
        self.request("test-associate", **association)
        reply = self.request("get-logins", id=association["id"], keys=[association], url=url)
        entries = [entry for entry in reply.get("entries", [])
                   if str(entry.get("expired")).lower() != "true"]
        if len(entries) != 1:
            raise KeePassError("keepass_entry")
        return entries[0]["password"].encode()


@contextmanager
def open_client():
    try:
        proxy = subprocess.Popen(
            ["keepassxc-proxy"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise KeePassError("missing.keepassxc-proxy") from None
    with proxy:
        try:
            yield Client(proxy)
        except BrokenPipeError:
            raise KeePassError("keepass_unavailable") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise KeePassError("keepass_protocol") from None
        finally:
            if proxy.poll() is None:
                proxy.kill()
