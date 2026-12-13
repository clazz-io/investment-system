"""Explicit single-origin handoff only. Never send a key, local path or broker CSV."""

from __future__ import annotations

import base64
import os
import re
import stat
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit
from uuid import UUID

from .broker_scalars import identifier, integer
from .research_pools import read_json
from .research_store import encode


class Rejected(ValueError):
    def __init__(self, status):
        self.status = status
        super().__init__("WealthOS rejected request")


def service(origin):
    if (
        "?" in origin
        or "#" in origin
        or "\\" in origin
        or not origin.isascii()
        or re.search(r"[\x00-\x20\x7f]", origin)
    ):
        raise ValueError("origin only")
    url = urlsplit(origin)
    if (
        not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in {"", "/"}
        or url.port == 0
        or "%" in url.netloc
    ):
        raise ValueError("origin only")
    if url.scheme == "https":
        return HTTPSConnection(url.hostname, url.port, timeout=15)
    if url.scheme == "http" and url.hostname == "127.0.0.1" and url.port is not None:
        return HTTPConnection(url.hostname, url.port, timeout=15)
    raise ValueError("trusted HTTPS origin or explicit IPv4 loopback port required")


def credential(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 128
        ):
            raise ValueError("private token file required")
        data = f.read(129).strip()
        if not re.fullmatch(rb"[A-Za-z0-9_-]{43}", data):
            raise ValueError("invalid token file")
        return data


def request(origin, space, token_file, signed=None):
    conn = service(origin)
    try:
        path = "/api/v1/spaces/" + str(UUID(space))
        headers = {
            "Authorization": b"Bearer " + credential(token_file),
            "Accept": "application/json",
            "Cache-Control": "no-store",
        }
        if signed is None:
            conn.request("GET", path + "/review-drafts", headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            conn.request("POST", path + "/investments", encode(signed).encode(), headers)
        # http.client never follows redirects or reads proxy variables.
        response = conn.getresponse()
        if response.status != 200:
            raise Rejected(response.status)
        if response.headers.get_content_type() != "application/json":
            raise ValueError("unexpected response")
        data = read_json(response.read((2 << 20) + 1))
        if signed is not None:
            if not isinstance(data, dict) or integer(data["version"], False) < 1:
                raise ValueError("invalid publication receipt")
            return data["version"]
        if not isinstance(data, list):
            raise ValueError("malformed draft response")
        drafts = []
        identities = set()
        for row in data:
            if not isinstance(row, dict):
                raise ValueError("malformed draft")
            version, sid, note = row["version"], identifier(row["securityId"]), row["note"]
            if (
                integer(version, False) < 1
                or (version, sid) in identities
                or not isinstance(note, str)
                or not note.strip()
                or len(note) > 16384
            ):
                raise ValueError("malformed or duplicate draft")
            identities.add((version, sid))
            drafts.append(dict(version=version, securityId=sid, note=note, status="pending"))
        return dict(contract="wealthos.review-inbox.v1", space=str(UUID(space)), drafts=drafts)
    finally:
        conn.close()


def checked_envelope(raw, public):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    signed = read_json(raw, 6 << 20)
    if not isinstance(signed, dict) or set(signed) != {"payload", "signature"}:
        raise ValueError("unexpected envelope")
    payload = base64.b64decode(signed["payload"], validate=True)
    sig = base64.b64decode(signed["signature"], validate=True)
    key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public.strip(), validate=True))
    try:
        key.verify(sig, payload)
    except InvalidSignature:
        raise ValueError("invalid signature") from None
    doc = read_json(payload, 4_100_000)
    if (
        not isinstance(doc, dict)
        or doc.get("contract") != "wealthos.investment.v2"
        or type(doc.get("demo")) is not bool
        or not doc.get("accounts")
    ):
        raise ValueError("expected WealthOS v2 broker statement")
    return signed
