"""Private enrollment result formatting; no message sends or public endpoints."""
import re
from urllib.parse import urlsplit

def private_setup(origin, token, *, actor_id, recipient_id):
    """Only return the credential to the authenticated enrollment recipient.

    The future Discord interaction adapter must source both IDs from trusted
    interaction context and deliver this result privately, never via a channel.
    """
    if type(actor_id) is not int or actor_id <= 0 or type(recipient_id) is not int or recipient_id != actor_id:
        raise ValueError("Private enrollment recipient mismatch")
    if not isinstance(origin, str) or any(c.isspace() for c in origin):
        raise ValueError("Explicit HTTPS receiver origin required")
    u = urlsplit(origin)
    if (u.scheme != "https" or not u.hostname or u.username or u.password
            or u.path not in ("", "/") or u.query or u.fragment):
        raise ValueError("Explicit HTTPS receiver origin required")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token):
        raise ValueError("Invalid account token")
    return {"webhook_url": origin.rstrip("/") + "/dink?token=" + token,
            "instructions": "Add this private URL to Dink. Keep your other destinations unchanged. Never share this URL."}
