"""dubizzle transport: plain curl_cffi with browser-impersonated TLS. No
browser here.

Two kinds of upstream call:

  SEARCH   the site's own Algolia proxy (algolia.dubizzle.com), the call every
           list page of the site makes. It asks for no cookie and passes from
           the pod's own IP (config.DUBIZZLE_EXIT; pod probe 2026-12-05). When
           the proxy keeps failing, the same request goes to Algolia's own host
           with the application id and key the site's pages publish.
  API      the site's JSON API (/svc/..., /en/.../svc/...) behind Imperva: it
           needs the cookies a real browser earned (recipes/dubizzle.py,
           minted on the browser box, replayed here over curl on the pod's own
           IP) and an anonymous access token, which one POST of /en/auth/login/v6/
           hands to anyone holding the cookies (24 hours by its own expiry).
           A listing's page carries the same record in its __NEXT_DATA__, and
           is the fallback when the API call fails.

What one mint is good for (measured 2026-12-05, notes/config/dubizzle.md,
"Above DUBIZZLE_COOKIE_USES"). A call carries the WHOLE cookie set the box's
browser held (reese84, incap_ses_*, nlbi_*, ...) as one fixed header: so
sent, one mint answered 3,000 calls in 36 minutes (83 a minute) and 100
calls sent 16 at once, none refused. With `reese84` alone the site refuses
the 37th call of a cookie, earlier under a burst. Cookies live in an
identity_pool.Pool shared by every thread, in a few slots: each is used for
DUBIZZLE_COOKIE_USES calls and DUBIZZLE_COOKIE_MAX_AGE seconds, and a call
takes the first slot whose cookie served fewer than
DUBIZZLE_COOKIE_USES_PER_MINUTE calls in the last minute.

What a mint costs: the site puts a captcha in front of a browser that came
as a new visitor about 18-20 times in an hour, for one to two hours. So
mints are counted per hour (DUBIZZLE_MINTS_PER_HOUR, failed ones too) as
well as per minute, a failed mint pauses the box for
DUBIZZLE_MINT_FAILURE_PAUSE seconds, and a call that cannot get a new cookie
rides another slot's or is refused at once: it never waits for a mint that
cannot come.

A refusal is not an HTTP error: a page answers HTTP 200 "Pardon Our
Interruption" (no cookie, or it expired) or "Request unsuccessful. Incapsula
incident ID" (the cookie is spent or flagged); an API call answers 403 with
the same small HTML. Either retires the cookie and the retry rides a new one.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  DubizzleUpstreamError  transport failure / 5xx                    retryable
  DubizzleBlocked        refusal page / 403 / 429 / mint failed     retryable
  DubizzleBusy           the minute's / hour's mints are spent      503 + Retry-After
  DubizzleBadRequest     upstream 400                               never retried
  DubizzleNotFound       404 / the site's not-found page            never retried
  DubizzleSignInOnly     401 / 403 on a call the site keeps for     never retried
                         signed-in or in-country visitors           (callers treat it as "no value")
"""
import collections
import json
import math
import os
import sys
import threading
import time
from urllib.parse import quote, urlsplit

# Allow direct execution (python dubizzle/fetch.py): flat imports resolve
# like under the server. Idempotent when imported normally.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import browser_client
import config
import egress
import identity_pool
from browser_client import BoxRefused, BoxUnavailable
from scraper_errors import BadRequest, Blocked, NotFound, Unavailable, UpstreamError
from scraper_utils import retry, sessions
from dubizzle.refs import SITE

BOX_SITE = "dubizzle"
COOKIE_NAME = "reese84"
IMPERSONATE = "chrome"
TIMEOUT = 25
MINT_WAIT = 60            # seconds a caller waits for a cookie on its way (a mint took 10-32 s)
MAX_RETRY_AFTER = 600     # the longest Retry-After a caller is told when the hour's mints are spent
SITE_DOMAIN = "dubizzle"  # a minted cookie is the site's when its domain holds this

ALGOLIA_PROXY = "https://algolia.dubizzle.com/1/indexes/*/queries"
ALGOLIA_HOST = "https://{app}-dsn.algolia.net/1/indexes/*/queries"
ALGOLIA_AGENT = "Algolia for JavaScript (5.60.0); Lite (5.60.0); Browser"
LOGIN_PATH = "/en/auth/login/v6/"

# The headers of the site's own calls (samples/calls of 2026-12-05). The
# session adds user-agent, the client hints, accept-language and
# accept-encoding by itself.
ALGOLIA_HEADERS = {
    "accept": "application/json",
    "content-type": "text/plain",
    "origin": SITE,
    "referer": SITE + "/",
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "x-algolia-api-key": "",              # the proxy fills both in; the page sends them empty
    "x-algolia-application-id": "",
}
API_HEADERS = {
    "accept": "application/json",
    "content-type": "application/json;charset=UTF-8",
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}
LOGIN_HEADERS = dict(API_HEADERS, **{"cache-control": "must-revalidate, max-age=0, no-cache, no-store"})
PAGE_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,"
              "application/signed-exchange;v=b3;q=0.7",
    "cache-control": "max-age=0",
    "priority": "u=0, i",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
}

# Text only a refusal carries. The interstitial is 5,996 bytes, the incident
# page about 1,100, the API's 403 about 960: none is a real answer.
REFUSAL_MARKERS = ("Pardon Our Interruption", "Incapsula incident ID", "_Incapsula_Resource")
REFUSAL_MAX_BYTES = 20000
NOT_FOUND_TITLE = "<title>dubizzle.com</title>"       # the title of the site's not-found page
NEXT_DATA_OPEN = '<script id="__NEXT_DATA__" type="application/json">'


class DubizzleUpstreamError(UpstreamError):
    """Transport failure or 5xx — retryable."""


class DubizzleBlocked(DubizzleUpstreamError, Blocked):
    """A refusal page, 403 / 429, or a cookie the box could not mint —
    retryable on a new cookie."""


class DubizzleBusy(Unavailable):
    """The minute's or the hour's mints are spent and no cookie has a use
    left: nothing was sent. 503 with Retry-After."""

    def __init__(self, message, retry_after=20):
        super().__init__(message)
        self.retry_after = max(1, int(math.ceil(retry_after)))


class DubizzleBadRequest(BadRequest):
    """Upstream 400 — never retried."""


class DubizzleNotFound(NotFound):
    """The listing / agent / agency / project / profile does not exist — never retried."""


class DubizzleSignInOnly(Exception):
    """A call the site answers only to a signed-in visitor (401) or one in
    the UAE (403 "not available in your country"). Never retried; callers
    leave the value empty."""


# ---- sessions ----------------------------------------------------------------------
# One session per request thread on the exit config.DUBIZZLE_EXIT names; the
# thread-local holds the session only. Nothing lives in its jar: the cookie
# of a call goes out as an explicit header, so one thread can carry any
# cookie of the pool.
_local = threading.local()


def _session():
    return sessions.thread_session(_local, lambda: egress.exit_session(config.DUBIZZLE_EXIT, impersonate=IMPERSONATE))


def _drop_session():
    """Close the thread's session so the retry rides a fresh connection (and exit)."""
    sessions.drop(_local)


def _retrying(fn):
    """Run fn() under the shared retry policy (DubizzleUpstreamError only;
    NotFound / BadRequest / DubizzleBusy / DubizzleSignInOnly surface at once)."""
    return retry.run(fn, config, DubizzleUpstreamError, lambda e: _drop_session())


def _send(method, url, headers, body=None):
    sess = _session()
    try:
        sess.cookies.clear()
    except Exception:
        pass
    try:
        if method == "POST":
            return sess.post(url, data=body, headers=headers, timeout=TIMEOUT)
        return sess.get(url, headers=headers, timeout=TIMEOUT)
    except Exception as e:
        raise DubizzleUpstreamError(f"request failed: {type(e).__name__}: {e}")


# ---- search (Algolia) --------------------------------------------------------------

def _algolia_once(url, headers, requests, label):
    resp = _send("POST", url, headers, json.dumps({"requests": requests}, separators=(",", ":")))
    status = resp.status_code
    if status in (403, 429):
        raise DubizzleBlocked(f"HTTP {status} on {label}")
    if status in (400, 404):
        # a filter the index does not have, or an index that does not exist: this module built the request
        try:
            message = resp.json().get("message")
        except Exception:
            message = None
        raise DubizzleBadRequest(f"the site's search refused {label}: {message or f'HTTP {status}'}")
    if status != 200:
        raise DubizzleUpstreamError(f"HTTP {status} on {label}")
    try:
        results = resp.json()["results"]
    except Exception:
        raise DubizzleBlocked(f"non-JSON answer on {label}: {(resp.text or '')[:120]!r}")
    if not isinstance(results, list) or len(results) != len(requests):
        raise DubizzleUpstreamError(f"unexpected answer on {label}")
    return results


def search(requests, label="search"):
    """The answers of one multi-index search call: one result dict
    ({hits, nbHits, nbPages, page, hitsPerPage, ...}) per request, in order.
    The site's proxy first; Algolia's own host once the proxy's tries are spent."""
    proxy_url = f"{ALGOLIA_PROXY}?x-algolia-agent={quote(ALGOLIA_AGENT)}"
    try:
        return _retrying(lambda: _algolia_once(proxy_url, ALGOLIA_HEADERS, requests, label))
    except DubizzleBadRequest:
        raise
    except DubizzleUpstreamError as first:
        headers = dict(ALGOLIA_HEADERS, **{"x-algolia-api-key": config.DUBIZZLE_ALGOLIA_KEY,
                                           "x-algolia-application-id": config.DUBIZZLE_ALGOLIA_APP})
        url = (ALGOLIA_HOST.format(app=config.DUBIZZLE_ALGOLIA_APP.lower())
               + f"?x-algolia-agent={quote(ALGOLIA_AGENT)}")
        try:
            return _algolia_once(url, headers, requests, label)
        except DubizzleUpstreamError:
            raise first


def search_one(request, label="search"):
    return search([request], label)[0]


# ---- the cookie pool ---------------------------------------------------------------

class Cookie(identity_pool.Identity):
    """One mint: `value` is the Cookie header of a call (every cookie the
    box's browser held for the site), with the monotonic times of its last
    calls (the pace of a slot)."""

    def __init__(self, value, exit=None, expires_at=None):
        super().__init__(value, exit=exit, expires_at=expires_at)
        self.calls = collections.deque()


def _cookie_of(ident):
    """The Cookie header of one mint: reese84 AND the site's other cookies
    the browser held (incap_ses_*, nlbi_*, ...), or None without reese84.
    The session cookies are what lets one mint serve hundreds of calls: with
    reese84 alone the site refuses the 37th (notes/config/dubizzle.md)."""
    pairs = {}
    for cookie in ident.get("cookies") or []:
        name, value = cookie.get("name"), cookie.get("value")
        if name and value and SITE_DOMAIN in (cookie.get("domain") or SITE_DOMAIN):
            pairs[name] = value
    minted = (ident.get("tokens") or {}).get(COOKIE_NAME)
    if minted:
        pairs[COOKIE_NAME] = minted
    if not pairs.get(COOKIE_NAME):
        return None
    return "; ".join(f"{name}={value}" for name, value in pairs.items())


class MintsSpent(identity_pool.MintBudgetExceeded):
    """The hour's mints are spent; `retry_after` = seconds until one is free."""

    def __init__(self, message, retry_after):
        super().__init__(message)
        self.retry_after = retry_after


_mint_times = collections.deque()       # monotonic times of the mints asked of the box in the last hour (failed ones too)
_mint_lock = threading.Lock()


def _charge_hour(charge=True):
    """One mint against config.DUBIZZLE_MINTS_PER_HOUR (`charge=False` only
    asks whether the hour has one left: MintsSpent when it has none). The
    site puts a captcha in front of a browser that came about 20 times in an
    hour as a new visitor, for more than an hour: the budget stays under that."""
    cap = config.DUBIZZLE_MINTS_PER_HOUR
    now = time.monotonic()
    with _mint_lock:
        while _mint_times and now - _mint_times[0] >= 3600:
            _mint_times.popleft()
        if cap and len(_mint_times) >= cap:
            wait = 3600 - (now - _mint_times[0])
            raise MintsSpent(f"{cap} cookie mints in the last hour, the next is free in {wait:.0f} s", wait)
        if charge:
            _mint_times.append(now)


_mint_failure = {"at": None, "error": ""}        # the last failed mint: when (monotonic) and what the box said


class MintPaused(Exception):
    """A mint failed less than config.DUBIZZLE_MINT_FAILURE_PAUSE seconds ago:
    the box is not asked."""


def _check_pause():
    failed_at = _mint_failure["at"]
    if failed_at is None:
        return
    since = time.monotonic() - failed_at
    if since < config.DUBIZZLE_MINT_FAILURE_PAUSE:
        raise MintPaused(f"cookie mint failed {since:.0f} s ago, the box is asked again after "
                         f"{config.DUBIZZLE_MINT_FAILURE_PAUSE} s: {_mint_failure['error']}")


def _mint(key, hint):
    """The pool's mint function: the box opens one page of the site and hands
    back its cookies. Box errors propagate (the pool never catches); an
    answer without the reese84 cookie is a BoxRefused. A failure starts the
    pause, for the callers that waited on this mint too: none of them asks
    the box again."""
    _check_pause()
    _charge_hour()
    proxy = hint or egress.exit_proxy(config.DUBIZZLE_MINT_EXIT)
    started = time.monotonic()
    try:
        value = _cookie_of(browser_client.mint(BOX_SITE, proxy=proxy))
        if not value:
            raise BoxRefused("the browser box answered without a reese84 cookie")
    except (BoxUnavailable, BoxRefused) as e:
        _mint_failure.update(at=time.monotonic(), error=f"{type(e).__name__}: {e}")
        raise
    print(f"dubizzle: cookies minted for slot {key} in {time.monotonic() - started:.1f}s "
          f"({len(_mint_times)} mints in the last hour)")
    return Cookie(value, exit=proxy, expires_at=time.time() + config.DUBIZZLE_COOKIE_MAX_AGE)


_cookies = identity_pool.Pool(
    BOX_SITE, _mint,
    budget=lambda: config.DUBIZZLE_COOKIE_USES,
    max_age=lambda: config.DUBIZZLE_COOKIE_MAX_AGE,
    mint_ahead_at=lambda: config.DUBIZZLE_COOKIE_MINT_AHEAD,
    mint_wait=MINT_WAIT,
    mints_per_minute=lambda: config.DUBIZZLE_MINTS_PER_MINUTE)
_pace_lock = threading.Lock()
_waiting = collections.Counter()    # slot -> picks whose cookie has not come yet (a mint takes up to 16 s); under _pace_lock


def _slots():
    return [str(n) for n in range(max(1, int(config.DUBIZZLE_COOKIE_SLOTS)))]


def _recent(cookie, now):
    """Calls `cookie` served in the last minute."""
    while cookie.calls and now - cookie.calls[0] >= 60:
        cookie.calls.popleft()
    return len(cookie.calls)


def _pick_slot():
    """The slot the next call rides: the first whose cookie is under its
    pace, else the first empty one under it (it gets a cookie), else the
    least used. The pick is a reservation: it counts in the slot's pace from
    this moment, so the calls of a burst that arrive together do not all see
    one slot as free. _settle() ends it."""
    now = time.monotonic()
    slots = _slots()
    pace = config.DUBIZZLE_COOKIE_USES_PER_MINUTE
    with _pace_lock:
        cookies = {slot: _cookies.peek(slot) for slot in slots}
        load = {slot: _waiting[slot] + (_recent(cookie, now) if cookie is not None else 0)
                for slot, cookie in cookies.items()}
        under = [slot for slot in slots if load[slot] < pace]
        slot = (next((s for s in under if cookies[s] is not None), None) or next(iter(under), None)
                or min(slots, key=load.get))
        _waiting[slot] += 1
        return slot


def _settle(slot, cookie=None):
    """The end of one pick of `slot`: its call counts on `cookie`, the one
    the pool handed out (a newer one than the pick saw when that one was
    spent), or on nothing when no cookie came."""
    with _pace_lock:
        _waiting[slot] -= 1
        if cookie is not None:
            cookie.calls.append(time.monotonic())


def _other_live(slot):
    """One use of a cookie another slot holds, or None: no mint."""
    for other in _slots():
        if other != slot and _cookies.peek(other) is not None:
            cookie = _cookies.get(other, mint=False)
            if cookie is not None:
                return cookie
    return None


def _cookie():
    """A cookie for one call (one use is charged; a spent or aged one is
    replaced by the pool, single-flight). A call never waits for a mint that
    cannot come. When its slot needs a new cookie and the box may not be
    asked (a mint failed less than config.DUBIZZLE_MINT_FAILURE_PAUSE seconds
    ago, or the minute's or the hour's mints are spent), or the box fails,
    a cookie of another slot that still serves carries the call; with none
    the call is refused at once: DubizzleBlocked after a failed mint,
    DubizzleBusy (503 + Retry-After) when the mints are spent."""
    slot = _pick_slot()
    cookie = None
    try:
        try:
            if _cookies.peek(slot) is None:
                _check_pause()
            cookie = _cookies.get(slot)
        except MintPaused as e:
            cookie = _other_live(slot)
            if cookie is None:
                raise DubizzleBlocked(str(e))
        except identity_pool.MintBudgetExceeded as e:
            cookie = _other_live(slot)
            if cookie is None:
                spent = e
                if not isinstance(e, MintsSpent):
                    # The pool counts its minute before _mint looks at the
                    # pause and the hour (the tries those two turn away count
                    # in it too), so the minute's refusal can stand in front
                    # of either: the call is answered as _mint would have.
                    try:
                        _check_pause()
                        _charge_hour(charge=False)
                    except MintPaused as paused:
                        raise DubizzleBlocked(str(paused))
                    except MintsSpent as hour:
                        spent = hour
                raise DubizzleBusy(f"dubizzle: {spent}",
                                   retry_after=min(getattr(spent, "retry_after", 20), MAX_RETRY_AFTER))
        except (BoxUnavailable, BoxRefused) as e:
            cookie = _other_live(slot)
            if cookie is None:
                raise DubizzleBlocked(f"cookie mint failed: {type(e).__name__}: {e}")
    finally:
        _settle(slot, cookie)           # a pick that got no cookie gives its place back
    return cookie


# ---- the anonymous access token ----------------------------------------------------

def _is_refusal(resp):
    text = resp.text or ""
    return len(text) < REFUSAL_MAX_BYTES and any(marker in text for marker in REFUSAL_MARKERS)


def _login_once(cookie, exit_name=None):
    """One POST of the token call, on the thread's session or, with
    `exit_name`, on a session of that exit made for this one call."""
    headers = dict(LOGIN_HEADERS, **{"origin": SITE, "referer": SITE + "/", "x-access-token": "undefined",
                                     "cookie": cookie.value})
    if exit_name is None:
        return _send("POST", SITE + LOGIN_PATH, headers, "{}")
    sess = egress.exit_session(exit_name, impersonate=IMPERSONATE)
    try:
        return sess.post(SITE + LOGIN_PATH, data="{}", headers=headers, timeout=TIMEOUT)
    except Exception as e:
        raise DubizzleUpstreamError(f"token call failed: {type(e).__name__}: {e}")
    finally:
        try:
            sess.close()
        except Exception:
            pass


def _login(key, hint):
    """The pool's mint function for the access token: one POST, as the page
    sends it before its first API call. The site counts sign-ins per address
    (HTTP 423 "maximum number of login attempts, try again in 5 minutes",
    seen from the pod 2026-12-05): the call then goes out once through
    config.DUBIZZLE_LOGIN_FALLBACK_EXIT."""
    cookie = _cookie()
    resp = _login_once(cookie)
    if resp.status_code == 423 and config.DUBIZZLE_LOGIN_FALLBACK_EXIT:
        print("dubizzle: the token call is locked on this address (HTTP 423); asking through "
              f"{config.DUBIZZLE_LOGIN_FALLBACK_EXIT}")
        resp = _login_once(cookie, config.DUBIZZLE_LOGIN_FALLBACK_EXIT)
    if resp.status_code != 200 or _is_refusal(resp):
        if _is_refusal(resp):
            _cookies.retire(cookie)
        raise DubizzleBlocked(f"HTTP {resp.status_code} on the token call")
    try:
        token = resp.json()["access_token"]
    except Exception:
        raise DubizzleBlocked("the token call answered without a token")
    return identity_pool.Identity(token, expires_at=time.time() + config.DUBIZZLE_TOKEN_MAX_AGE)


_tokens = identity_pool.Pool(BOX_SITE + "-token", _login, max_age=lambda: config.DUBIZZLE_TOKEN_MAX_AGE)


# ---- API calls ---------------------------------------------------------------------

def _detail(resp):
    """The API's own error text ({"detail": ...} / {"description": ...})."""
    try:
        body = resp.json()
    except Exception:
        return ""
    if isinstance(body, dict):
        for key in ("detail", "description", "status", "message"):
            if isinstance(body.get(key), str) and body[key]:
                return body[key]
    return ""


def _classify(resp, cookie, token, label):
    """The decoded JSON of a 200; anything else as the site's error."""
    status = resp.status_code
    if _is_refusal(resp):
        _cookies.retire(cookie)                 # spent, flagged or expired: the retry mints
        raise DubizzleBlocked(f"refused on {label} (HTTP {status})")
    detail = _detail(resp)
    if status == 401 and "jwt" in detail.lower():
        if token is not None:
            _tokens.retire(token)
        raise DubizzleBlocked(f"the access token was refused on {label}")
    if status == 401 or (status == 403 and "country" in detail.lower()):
        raise DubizzleSignInOnly(detail or f"HTTP {status} on {label}")
    if status in (403, 429):
        raise DubizzleBlocked(f"HTTP {status} on {label}")
    if status == 404:
        raise DubizzleNotFound(f"{label} not found")
    if status == 400:
        raise DubizzleBadRequest(detail or f"HTTP 400 on {label}")
    if status != 200:
        raise DubizzleUpstreamError(f"HTTP {status} on {label}")
    try:
        return resp.json()
    except Exception:
        raise DubizzleBlocked(f"non-JSON answer on {label}: {(resp.text or '')[:120]!r}")


def api_get(url, label):
    """One GET of the site's JSON API with a pooled cookie and the access
    token -> the decoded JSON."""
    origin = "https://" + urlsplit(url).netloc

    def once():
        cookie = _cookie()
        try:
            token = _tokens.get()
        except DubizzleUpstreamError:
            raise
        headers = dict(API_HEADERS, **{"referer": origin + "/", "x-access-token": token.value,
                                       "cookie": cookie.value})
        return _classify(_send("GET", url, headers), cookie, token, label)
    return _retrying(once)


# ---- pages (the fallback of a listing's API call) ------------------------------------

def next_data(html):
    """The JSON a page carries in its __NEXT_DATA__ script, or None."""
    start = (html or "").find(NEXT_DATA_OPEN)
    if start < 0:
        return None
    start += len(NEXT_DATA_OPEN)
    end = html.find("</script>", start)
    try:
        return json.loads(html[start:end])
    except ValueError:
        return None


def page_payload(data, action):
    """The payload of one redux action a page's __NEXT_DATA__ carries
    (`listings/detailRequest/fulfilled` ...), or None."""
    actions = (((data or {}).get("props") or {}).get("pageProps") or {}).get("reduxWrapperActionsGIPP") or []
    for item in actions:
        if isinstance(item, dict) and item.get("type") == action:
            return item.get("payload")
    return None


def page_get(url, action, label):
    """One page of the site with a pooled cookie -> the payload of `action`
    in its __NEXT_DATA__. The site's not-found page is DubizzleNotFound."""
    def once():
        cookie = _cookie()
        resp = _send("GET", url, dict(PAGE_HEADERS, **{"cookie": cookie.value}))
        if _is_refusal(resp):
            _cookies.retire(cookie)
            raise DubizzleBlocked(f"refused on {label} (HTTP {resp.status_code})")
        text = resp.text or ""
        if resp.status_code == 404 or NOT_FOUND_TITLE in text[:3000]:
            raise DubizzleNotFound(f"{label} not found")
        if resp.status_code in (403, 429):
            raise DubizzleBlocked(f"HTTP {resp.status_code} on {label}")
        if resp.status_code != 200:
            raise DubizzleUpstreamError(f"HTTP {resp.status_code} on {label}")
        payload = page_payload(next_data(text), action)
        if not isinstance(payload, dict):
            raise DubizzleUpstreamError(f"the page of {label} carries no data")
        return payload
    return _retrying(once)


# ---- the surfaces ------------------------------------------------------------------

SECTION_ACTION = "listings/detailRequest/fulfilled"
PROPERTY_ACTION = "listings/detailPropertyRequest/fulfilled"


def fetch_listing(section, uuid, link=None):
    """A car / classified ad / job in full: {listing, lister, leads, ...}.
    `section` is the path segment the site's own pages call from (motors,
    classified, jobs); the answer is the same under any of them, whatever
    the listing is (2026-12-05). With `link` (the listing's page) the page
    is read when the API call fails."""
    label = f"listing {uuid}"
    try:
        return api_get(f"{SITE}/{section}/svc/buyer/api/v2/listings/{uuid}/", label)
    except DubizzleNotFound:
        raise
    except DubizzleUpstreamError:
        if not link:
            raise
        return page_get(link, SECTION_ACTION, label)


def fetch_listing_profile(category_id, uuid):
    """The seller block the page loads when a visitor asks for the phone
    number: {full_name, phone_number, date_joined, is_agent, photo_url}.
    DubizzleSignInOnly where the site keeps it for signed-in visitors."""
    return api_get(f"{SITE}/svc/buyer/api/v1/listings/{category_id}/{uuid}/listing-profile/",
                   f"seller of listing {uuid}")


def fetch_property(link):
    """A property in full, by its page link (https://<city>.dubizzle.com/property-for-.../<slug>/)."""
    parts = urlsplit(link)
    path = parts.path.strip("/")
    purpose = path.split("/", 1)[0]
    label = f"property {path.rsplit('/', 1)[-1]}"
    url = f"https://{parts.netloc}/en/{purpose}/dpv/svc/legacy/api/v3/listing/{path}/"
    try:
        return api_get(url, label)
    except DubizzleNotFound:
        raise
    except DubizzleUpstreamError:
        return page_get(link, PROPERTY_ACTION, label)


def fetch_agent(slug):
    return api_get(f"{SITE}/en/property-for-rent/svc/bayut/api/v1/agent_profile/{slug}/", f"agent {slug}")


def fetch_agency(slug):
    return api_get(f"{SITE}/en/property-for-sale/dpv/svc/agency/api/v1/{slug}/", f"agency {slug}")


def fetch_project(slug):
    return api_get(f"{SITE}/en/property-for-sale/dpv/svc/projects/api/v1/new-project/{slug}/", f"project {slug}")


def fetch_seller(uuid, page=1):
    suffix = f"?page={page}" if page > 1 else ""
    return api_get(f"{SITE}/all/svc/buyer/api/v1/seller-profile/{uuid}/{suffix}", f"seller {uuid}")


def fetch_business(uuid):
    return api_get(f"{SITE}/svc/user/api/v1/businesses/public/{uuid}/", f"business {uuid}")


def fetch_business_reviews(uuid, cursor=None):
    """One page of a business's reviews, newest first: 10 a page whatever
    `items_per_page` says (50 and 100 were tried), the next page by the
    `cursor` of the answer's `next` link."""
    suffix = f"&cursor={quote(cursor, safe='')}" if cursor else ""
    return api_get(f"{SITE}/svc/user/user-ratings/?business_uuid={uuid}&reviewed_as=all{suffix}",
                   f"reviews of business {uuid}")
