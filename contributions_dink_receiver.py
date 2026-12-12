"""Local-only Dink observation harness. No Discord or point-award integration."""
import hashlib
import hmac
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer

from contributions_policy import normalize_rsn, positive_int

MAX_BODY = 10 * 1024 * 1024
MAX_JSON = 256 * 1024
MAX_ITEMS = 128


def unique_object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("Duplicate JSON key")
        result[k] = v
    return result


def decode_payload(content_type, body):
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_BODY:
        raise ValueError("Invalid request size")
    media = content_type.split(";", 1)[0].strip().lower()
    if media == "multipart/form-data":
        if "\r" in content_type or "\n" in content_type:
            raise ValueError("Invalid content type")
        message = BytesParser(policy=policy.default).parsebytes(
            ("Content-Type: " + content_type + "\r\nMIME-Version: 1.0\r\n\r\n").encode("ascii") + body)
        if not message.is_multipart() or message.defects:
            raise ValueError("Invalid multipart")
        parts = list(message.iter_parts())
        payloads = [part for part in parts if part.get_param("name", header="content-disposition") == "payload_json"]
        if len(parts) > 8 or len(payloads) != 1 or payloads[0].is_multipart() or payloads[0].defects:
            raise ValueError("Invalid payload_json")
        body = payloads[0].get_payload(decode=True)
    elif media != "application/json":
        raise ValueError("Unsupported media type")
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_JSON:
        raise ValueError("Invalid JSON size")
    data = json.loads(body.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid JSON number")))
    if not isinstance(data, dict):
        raise ValueError("Expected object")
    return data


def parse_observation(data, key):
    """Return minimal unverified evidence or None for out-of-scope notifications."""
    if data.get("type") != "LOOT" or data.get("seasonalWorld") is not False:
        return None
    if str(data.get("clanName", "")).strip().casefold() != "novus":
        return None
    rsn = normalize_rsn(data.get("playerName"))
    account_hash = data.get("dinkAccountHash")
    if not isinstance(account_hash, str) or not re.fullmatch(r"[A-Za-z0-9_+/=-]{16,256}", account_hash):
        raise ValueError("Missing account correlation")
    account = hmac.new(key, account_hash.encode(), hashlib.sha256).hexdigest()
    extra = data.get("extra")
    if not isinstance(extra, dict):
        raise ValueError("Missing loot metadata")
    source, category = extra.get("source"), extra.get("category")
    if not isinstance(source, str) or not source.strip() or len(source) > 160:
        raise ValueError("Invalid source")
    source = " ".join(source.split()).casefold()
    if source == "einar" or category not in ("NPC", "EVENT"):
        return None
    kc = extra.get("killCount")
    if kc is not None and not positive_int(kc):
        raise ValueError("Invalid kill count")
    items = extra.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("Invalid items")
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid item")
        item_id, quantity, price = item.get("id"), item.get("quantity"), item.get("priceEach")
        if not positive_int(item_id) or not positive_int(quantity) or item_id in seen:
            raise ValueError("Invalid or duplicate item")
        if type(price) is not int or not 0 <= price <= 2**63-1 or price * quantity > 2**63-1:
            raise ValueError("Invalid reported price")
        seen.add(item_id)
        result.append((item_id, quantity, price))
    result.sort()
    party = extra.get("party")
    party_status = "unavailable"
    party_names = []
    if party is not None:
        if not isinstance(party, list) or not 1 <= len(party) <= 100:
            raise ValueError("Invalid party")
        party_names = sorted(normalize_rsn(name) for name in party)
        if len(set(party_names)) != len(party_names) or rsn not in party_names:
            raise ValueError("Inconsistent party")
        metadata = extra.get("amascutMetadata")
        if metadata is not None:
            if not isinstance(metadata, dict):
                raise ValueError("Invalid raid metadata")
            size = metadata.get("teamSize")
            if size is not None and (type(size) is not int or size != len(party_names)):
                party_status = "conflicting"
            else:
                party_status = "reported"
        else:
            party_status = "reported"
    # No globally reliable event ID is documented. KC is a provisional replay
    # correlation only. Exclude prices/party/RSN from fingerprint so a retry
    # with mutable metadata cannot become a second observation.
    fingerprint = None
    if kc is not None:
        material = json.dumps([account, category, source, kc, [(i, q) for i,q,_ in result]], separators=(",", ":"))
        fingerprint = hashlib.sha256(material.encode()).hexdigest()
    return dict(account=account, rsn=rsn, source=source, category=category, kc=kc,
                items=result, party_status=party_status, party=party_names,
                fingerprint=fingerprint)


class ObservationStore:
    """Separate test database; never writes the production contributions ledger."""
    def __init__(self, path):
        self.path = str(path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS dink_test_observations (
                fingerprint TEXT PRIMARY KEY, received_at TEXT NOT NULL,
                evidence TEXT NOT NULL)""")

    def record(self, evidence):
        if evidence is None:
            return "ignored"
        if evidence["fingerprint"] is None:
            # Cannot distinguish legitimate repeated drops from replays.
            return "unkeyed"
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            cursor = db.execute("INSERT OR IGNORE INTO dink_test_observations VALUES (?,?,?)",
                (evidence["fingerprint"], datetime.now(timezone.utc).isoformat(),
                 json.dumps(evidence, separators=(",", ":"))))
            return "observed" if cursor.rowcount == 1 else "duplicate"


def make_server(store, secret, hash_key, port=0):
    """Loopback only; no production startup or public deployment supported."""
    if not isinstance(secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", secret):
        raise ValueError("Use a private random test route secret")
    if not isinstance(hash_key, bytes) or len(hash_key) < 32:
        raise ValueError("Use a separate private hash key")

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *args):
            # Do not log credentials, URLs, payloads or personal metadata.
            pass

        def respond(self, status, result):
            raw = json.dumps({"result": result}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            if not hmac.compare_digest(self.path.encode(), ("/dink/" + secret).encode()):
                return self.respond(404, "not_found")
            if self.headers.get("Transfer-Encoding"):
                return self.respond(400, "invalid")
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                    raise ValueError("Invalid length")
                size = int(lengths[0])
                if not 0 < size <= MAX_BODY:
                    return self.respond(413, "too_large")
                body = self.rfile.read(size)
                if len(body) != size:
                    raise ValueError("Incomplete body")
                data = decode_payload(self.headers.get("Content-Type", ""), body)
                evidence = parse_observation(data, hash_key)
                outcome = store.record(evidence)
            except (ValueError, TypeError, UnicodeError, RecursionError, TimeoutError):
                return self.respond(400, "invalid")
            except sqlite3.Error:
                return self.respond(503, "unavailable")
            return self.respond(200, outcome)

    return HTTPServer(("127.0.0.1", port), Handler)
