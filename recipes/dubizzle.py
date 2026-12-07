"""dubizzle (dubizzle/fetch.py): the box only EARNS the site's cookies; GKE
replays them over curl on the site's JSON API and pages.

Every page and every /svc, /api and /en/auth call of *.dubizzle.com sits
behind Imperva's bot check: without a `reese84` cookie a page answers HTTP
200 "Pardon Our Interruption" (5,996 bytes) and an API call 403, on every
exit and TLS profile (pod probe 2026-12-05). The site's search runs on its
Algolia proxy, which asks for no cookie, so only the detail calls need this.

A throwaway Chrome opens one page of the site: the first answer is the
interstitial, its script posts the sensor data, the answer of that POST is
the cookie, and the page then loads for real. `passed` is the cookie plus
the rendered page (__NEXT_DATA__), so a cookie is only handed back once the
site has honoured it. The seed is a page that does not exist: the site
answers it with its 410 KB not-found page, the smallest it has, and it
stays the same whatever is listed.

The cookies are the whole identity (2026-12-05): earned in Chrome on one
address they answered from datacenter and residential exits and from the
pod's own IP, with curl's own Chrome headers. dubizzle/fetch.py sends EVERY
cookie the browser held for the site (the identity's `cookies`: reese84,
incap_ses_*, nlbi_*, ...): so sent, one mint answered 3,000 calls in 36
minutes and was not refused when the run stopped. `reese84` alone is refused
on the 37th call (three cookies; earlier under a burst, after 13-30 calls).

The site counts how often a browser comes as a new visitor: after about
18-20 mints in an hour it puts a captcha in front of the next ones, for one
to two hours (the mint then fails with "challenge not cleared").
dubizzle/fetch.py keeps to 12 mints an hour.
"""
from browser_worker.types import CookieMint

COOKIE = "reese84"
RENDERED_MARKER = "__NEXT_DATA__"
SEED = "https://dubai.dubizzle.com/property-agents/a-0/"     # no such agent: the not-found page


class Dubizzle(CookieMint):
    name = "dubizzle"
    headless = False
    variants = {"": SEED}
    challenge_markers = ("_Incapsula_Resource", "Pardon Our Interruption")
    require_challenge = False         # an exit the site trusts gets the page at once, the cookie still arrives
    block_resources = ("image", "font", "media")
    timeout = 40
    poll = 0.5
    ttl_seconds = 840                 # the site's script renews its own cookie after 825-874 s

    def passed(self, cookies, driver):
        if COOKIE not in cookies:
            return False
        try:
            html = driver.content() or ""
        except Exception:
            return False
        return RENDERED_MARKER in html

    def tokens(self, cookies, driver):
        return {COOKIE: cookies[COOKIE]}


RECIPE = Dubizzle
