"""Configuration for the Dubizzle Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT             port the API listens on (default 8000)
    DUBIZZLE_PROXY   proxy URL for every request, e.g. http://user:pass@host:port
                     (default: none. Dubizzle answers your own connection, so you can
                     leave it unset)
    CACHE            0 fetches anew on every call (default 1: an answer is kept in memory for
                     a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

DUBIZZLE_PROXY = os.environ.get("DUBIZZLE_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
DUBIZZLE_ALGOLIA_APP = 'WD0PTZ13ZS'      # the search application Dubizzle's own pages publish
DUBIZZLE_ALGOLIA_KEY = 'cdd839b4fdac840289e88633779e8634'   # its public search-only key, published in the same pages: used only when Dubizzle's own search proxy keeps failing
DUBIZZLE_COOKIE_MAX_AGE = 1200
DUBIZZLE_COOKIE_MINT_AHEAD = 60
DUBIZZLE_COOKIE_SLOTS = 1
DUBIZZLE_COOKIE_USES = 1500
DUBIZZLE_COOKIE_USES_PER_MINUTE = 60
DUBIZZLE_EXIT = DUBIZZLE_PROXY      # the exit every session leaves through: your proxy, or direct
DUBIZZLE_LOGIN_FALLBACK_EXIT = None
DUBIZZLE_MINTS_PER_HOUR = 12
DUBIZZLE_MINTS_PER_MINUTE = 2
DUBIZZLE_MINT_EXIT = DUBIZZLE_PROXY      # the exit the code gives Chrome: your proxy, or direct
DUBIZZLE_MINT_FAILURE_PAUSE = 60
DUBIZZLE_SELLER_PHONES = True
DUBIZZLE_TOKEN_MAX_AGE = 20 * 3600
MAX_RETRIES = 3
RETRY_BACKOFF = 2
def burst_slots(share):
    return share


def exit_geo(proxy, timeout=12):
    """Geo of a proxy's exit IP, looked up THROUGH the proxy (ip-api.com, free
    tier, keyed per exit IP so the quota is never shared). Returns the dict
    {countryCode, regionName, city, lat, lon, timezone, query, proxy, hosting}
    or None on any failure — callers keep their configured/system timezone then.
    `proxy` / `hosting` are ip-api's flags for a known proxy address and for
    a server network (exit_pools.py reads them); lat/lon are camoufox's
    geolocation when its own GeoIP database does not know the exit
    (camoufox_driver.geo_fallback)."""
    try:
        import requests
        r = requests.get(
            "http://ip-api.com/json/?fields=status,countryCode,regionName,city,lat,lon,timezone,query,proxy,hosting",
            proxies={"http": proxy, "https": proxy}, timeout=timeout)
        d = r.json()
        if d.get("status") == "success" and d.get("timezone"):
            return d
    except Exception:
        pass
    return None

