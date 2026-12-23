"""
BMO's Gmail MCP server: read-only access to the owner's inbox.

It asks Google only for gmail.readonly, so nothing it does can send, change or
delete mail. Run bmo/tools/gmail_setup.py once to log in; BMO starts this server
itself from "mcp_servers" in config.json:

    "gmail": {"command": "<python>", "args": ["bmo/mcp_servers/gmail.py"]}
"""
import base64
import html
import json
import os
import re
import sys
from datetime import datetime
from email.utils import parseaddr, parsedate_to_datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import requests                                                  # noqa: E402
from mcp.server.mcpserver import MCPServer                       # noqa: E402
from bmo.paths import GMAIL_TOKEN                                # noqa: E402
from bmo.storage import save_json                                # noqa: E402

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
API = "https://gmail.googleapis.com/gmail/v1/users/me"
# The inbox without the Promotions and Social tabs: what people mean by "my emails".
INBOX = "in:inbox -category:promotions -category:social"
NOT_SET_UP = "Gmail isn't connected yet. On the Pi run: python bmo/tools/gmail_setup.py"

server = MCPServer("gmail")
_creds = None


def _session():
    """An authorised requests session, refreshing the login when it expires."""
    global _creds
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    if _creds is None:
        if not os.path.exists(GMAIL_TOKEN):
            return None
        _creds = Credentials.from_authorized_user_file(GMAIL_TOKEN, SCOPES)
    if not _creds.valid:
        _creds.refresh(Request())
        save_json(GMAIL_TOKEN, json.loads(_creds.to_json()), private=True)
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {_creds.token}"
    return s


def _get(s, path, **params):
    r = s.get(API + path, params=params, timeout=15)
    if r.status_code == 401:
        raise RuntimeError("Gmail login expired. Run: python bmo/tools/gmail_setup.py")
    if r.status_code >= 400:
        try:
            why = r.json()["error"]["message"]
        except Exception:
            why = r.text[:200]
        raise RuntimeError(f"Google refused ({r.status_code}): {why}")
    return r.json()


def _when(date_header):
    """'today 3:05 PM', 'yesterday 9:10 AM', 'Mon 17 Dec'."""
    try:
        d = parsedate_to_datetime(date_header).astimezone()
    except Exception:
        return date_header or ""
    days = (datetime.now().astimezone().date() - d.date()).days
    clock = d.strftime("%I:%M %p").lstrip("0")
    if days == 0:
        return f"today {clock}"
    if days == 1:
        return f"yesterday {clock}"
    return d.strftime("%a %d %b") + ("" if days < 300 else d.strftime(" %Y"))


def _headers(msg):
    return {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}


def _sender(value):
    name, addr = parseaddr(value or "")
    return name or addr or "unknown"


def _summaries(s, query, count):
    count = max(1, min(int(count or 5), 10))
    ids = _get(s, "/messages", q=query, maxResults=count).get("messages", [])
    if not ids:
        return "No emails found."
    lines = []
    for i, m in enumerate(ids, 1):
        msg = _get(s, f"/messages/{m['id']}", format="metadata",
                   metadataHeaders=["From", "Subject", "Date"])
        h = _headers(msg)
        unread = " (unread)" if "UNREAD" in msg.get("labelIds", []) else ""
        snippet = html.unescape(msg.get("snippet", ""))[:160]
        lines.append(f"{i}. From {_sender(h.get('from'))}, {_when(h.get('date'))}{unread}. "
                     f"Subject: {h.get('subject') or '(none)'}. {snippet} [id {m['id']}]")
    return "\n".join(lines)


def _body(payload):
    """The message text: the plain-text part, else the HTML part without tags."""
    plain, rich = [], []

    def walk(part):
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime in ("text/plain", "text/html"):
            text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
            (plain if mime == "text/plain" else rich).append(text)
        for p in part.get("parts", []) or []:
            walk(p)

    walk(payload)
    if plain:
        text = "\n".join(plain)
    else:
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", "\n".join(rich))
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"https?://\S+", "[link]", text)
    return re.sub(r"\s+", " ", text).strip()


@server.tool()
def latest_emails(count: int = 5, unread_only: bool = False) -> str:
    """The newest emails in the owner's inbox (not promotions or social), newest first:
    sender, time, subject and a preview. count is 1-10."""
    s = _session()
    if s is None:
        return NOT_SET_UP
    return _summaries(s, INBOX + (" is:unread" if unread_only else ""), count)


@server.tool()
def unread_count() -> str:
    """How many unread emails are in the owner's inbox."""
    s = _session()
    if s is None:
        return NOT_SET_UP
    inbox = _get(s, "/labels/INBOX")
    return f"{inbox.get('messagesUnread', 0)} unread emails in the inbox."


@server.tool()
def search_emails(query: str, count: int = 5) -> str:
    """Search the owner's mail with Gmail search words, e.g. 'from:sara',
    'subject:invoice', 'newer_than:7d', 'has:attachment', or plain words. count is 1-10."""
    s = _session()
    if s is None:
        return NOT_SET_UP
    return _summaries(s, query, count)


@server.tool()
def read_email(id: str) -> str:
    """The full text of one email, by the id that latest_emails or search_emails gave."""
    s = _session()
    if s is None:
        return NOT_SET_UP
    msg = _get(s, f"/messages/{id}", format="full")
    h = _headers(msg)
    return (f"From {_sender(h.get('from'))}, {_when(h.get('date'))}. "
            f"Subject: {h.get('subject') or '(none)'}.\n{_body(msg.get('payload', {}))[:2500]}")


if __name__ == "__main__":
    server.run()
