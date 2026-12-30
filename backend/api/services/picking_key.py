"""
The picking feed's secret, and keeping it out of places it should not be.

The feed address ends in a code:

    https://www.1800eichlers.com/api/picking/items/<code>

Capital C have made that same code the key for cancelling orders. It used to
be read-only - the worst a leak could do was expose the picking list. It can
now cancel orders and refund customers' cards, so anywhere the full address is
written down is now somewhere a refund key is written down.

Two of those existed in this codebase and both are fixed by `redact`:

* every sync logged the full address at INFO, once every ten minutes
* a failed fetch put the address in `last_sync_message` and `SyncLog.
  error_message`, and both are served to the admin screen

Use `extract` to get the key for an API call. Use `redact` for anything that
is logged, stored, or shown to a person.
"""
import re
from urllib.parse import urlsplit, urlunsplit

# A trailing path segment that looks like a secret: a UUID, or any long run of
# hex/base-ish characters. Deliberately broad - over-redacting a log line
# costs nothing, under-redacting leaks a refund key.
_SECRET_SEGMENT = re.compile(r'^[A-Za-z0-9_-]{16,}$')


def extract(url: str) -> str:
    """
    The code at the end of the picking address, or '' if there is not one.

    Query string and trailing slashes are ignored so a copy-pasted address
    still works.
    """
    if not url:
        return ''
    path = urlsplit(url.strip()).path.rstrip('/')
    if not path:
        return ''
    candidate = path.rsplit('/', 1)[-1]
    return candidate if _SECRET_SEGMENT.match(candidate) else ''


def redact(text: str) -> str:
    """
    Replace the secret segment of any picking address in `text` with '***'.

    Takes free text, not just a bare URL, because the worst offender is an
    exception message with the address embedded in it.
    """
    if not text:
        return text

    def _scrub(match):
        url = match.group(0)
        parts = urlsplit(url)
        path = parts.path.rstrip('/')
        if not path:
            return url
        head, _, last = path.rpartition('/')
        if not _SECRET_SEGMENT.match(last):
            return url
        return urlunsplit((
            parts.scheme, parts.netloc, f"{head}/***", parts.query, parts.fragment,
        ))

    text = re.sub(r'https?://[^\s\'"]+', _scrub, str(text))

    # Connection errors from `requests` carry the bare path, with no scheme or
    # host - "Max retries exceeded with url: /api/picking/items/<code>". That
    # is the commonest failure shape and it lands in last_sync_message, which
    # the admin screen shows, so it has to be caught too.
    return re.sub(
        r'(/[A-Za-z0-9._-]+)*/(?:picking|items)/[A-Za-z0-9_-]{16,}',
        lambda m: m.group(0).rsplit('/', 1)[0] + '/***',
        text,
    )
