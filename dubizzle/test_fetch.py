"""Offline tests for the dubizzle transport: what a refusal looks like, the
error taxonomy, the search call and its fallback host, the cookie pool (one
mint shared by every call, a use budget and a pace per cookie, a new cookie
after a refusal), the access token and the page fallback. Fake box, fake
sessions, no network.

    python -m pytest dubizzle/test_fetch.py -q
"""
import json
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import identity_pool  # noqa: E402
from browser_client import BoxRefused, BoxUnavailable  # noqa: E402
from scraper_errors import Blocked, NotFound, Unavailable  # noqa: E402
from dubizzle import fetch  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
UUID = "82a4fc0219c946e292da287a6818d9f1"
LINK = f"https://dubai.dubizzle.com/motors/used-cars/tank/500/2026/11/5/tank-500---{UUID}/"
TOKEN = json.dumps({"access_token": "jwt-1", "refresh_token": "r"})


def raw(name):
    with open(os.path.join(FX, name), encoding="utf-8") as f:
        return f.read()


class _Resp:
    def __init__(self, status=200, text='{"ok": true}'):
        self.status_code, self.text = status, text
        self.content = text.encode()

    def json(self):
        return json.loads(self.text)


class _Jar:
    def clear(self):
        pass


class _Session:
    """Answers by a rule (url, method -> answer) or from a queue whose last
    answer repeats; records what was sent."""

    def __init__(self, *answers, rule=None):
        self.answers, self.rule, self.calls, self.cookies = list(answers), rule, [], _Jar()

    def _answer(self, method, url, headers, data=None):
        self.calls.append({"method": method, "url": url, "headers": headers, "data": data})
        if self.rule is not None:
            answer = self.rule(method, url, len(self.calls))
        else:
            answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, url, headers=None, timeout=None):
        return self._answer("GET", url, headers)

    def post(self, url, data=None, headers=None, timeout=None):
        return self._answer("POST", url, headers, data)

    def close(self):
        pass


@pytest.fixture
def box(monkeypatch):
    """A fake browser box: every mint is a new cookie; `box.mints` lists the proxies it was sent."""
    class Box:
        mints = []
        fail = None

    def mint(site, proxy=None, variant=""):
        if Box.fail is not None:
            raise Box.fail
        Box.mints.append(proxy)
        return {"tokens": {"reese84": f"cookie-{len(Box.mints)}"}, "cookies": [], "expires_at": time.time() + 840}

    Box.mints, Box.fail = [], None
    monkeypatch.setattr(fetch.browser_client, "mint", mint)
    monkeypatch.setattr(config, "MAX_RETRIES", 3)
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)
    monkeypatch.setattr(config, "DUBIZZLE_MINT_EXIT", None)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES", 30)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES_PER_MINUTE", 100)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_MAX_AGE", 780)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_MINT_AHEAD", 0)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 2)
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_MINUTE", 100)
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_HOUR", 1000)
    monkeypatch.setattr(config, "DUBIZZLE_LOGIN_FALLBACK_EXIT", "datacenter:isp")
    monkeypatch.setattr(config, "DUBIZZLE_MINT_FAILURE_PAUSE", 60)
    fetch._cookies.reset()
    fetch._tokens.reset()
    fetch._mint_failure.update(at=None, error="")
    fetch._waiting.clear()
    fetch._mint_times.clear()
    yield Box
    fetch._cookies.reset()
    fetch._tokens.reset()
    fetch._mint_failure.update(at=None, error="")
    fetch._waiting.clear()
    fetch._mint_times.clear()


def _use(monkeypatch, *answers, rule=None):
    sess = _Session(*answers, rule=rule)
    monkeypatch.setattr(fetch, "_session", lambda: sess)
    monkeypatch.setattr(fetch, "_drop_session", lambda: None)
    return sess


def _api(answer=None):
    """A rule: the token call answers a token, every other call `answer` (a response or a function of the call number)."""
    def rule(method, url, n):
        if url.endswith(fetch.LOGIN_PATH):
            return _Resp(200, TOKEN)
        return answer(n) if callable(answer) else (answer or _Resp())
    return rule


def _cookies_sent(sess, method="GET"):
    return [c["headers"]["cookie"] for c in sess.calls if c["method"] == method]


# ---- what a refusal looks like ------------------------------------------------------

@pytest.mark.parametrize("name,status", [("refused_interstitial.html", 200), ("refused_api_403.html", 403)])
def test_a_refusal_is_known_by_its_text_not_its_status(name, status):
    assert fetch._is_refusal(_Resp(status, raw(name)))


def test_a_real_answer_is_not_a_refusal():
    assert not fetch._is_refusal(_Resp(200, raw("car.json")))
    assert not fetch._is_refusal(_Resp(404, raw("listing_not_found.json")))
    # a full page mentions Imperva's script too, but is far larger than any refusal
    page = "<html>" + "x" * fetch.REFUSAL_MAX_BYTES + '<script src="/_Incapsula_Resource?x"></script></html>'
    assert not fetch._is_refusal(_Resp(200, page))


def test_the_incident_page_is_a_refusal():
    body = "<html><body>Request unsuccessful. Incapsula incident ID: 1203000720164738552-212</body></html>"
    assert fetch._is_refusal(_Resp(200, body))


# ---- the search service -------------------------------------------------------------

def _results(*hit_lists):
    return _Resp(200, json.dumps({"results": [{"hits": hits, "nbHits": len(hits)} for hits in hit_lists]}))


def test_search_asks_the_sites_own_proxy_without_a_cookie(monkeypatch):
    sess = _use(monkeypatch, _results([{"id": 1}]))
    request = {"indexName": "motors.com", "query": "", "filters": '("site.id":"2")'}
    assert fetch.search_one(request) == {"hits": [{"id": 1}], "nbHits": 1}
    call = sess.calls[0]
    assert call["method"] == "POST" and call["url"].startswith("https://algolia.dubizzle.com/1/indexes/*/queries?")
    assert json.loads(call["data"]) == {"requests": [request]}
    assert "cookie" not in call["headers"]
    assert call["headers"]["x-algolia-api-key"] == "" and call["headers"]["x-algolia-application-id"] == ""
    assert call["headers"]["origin"] == "https://uae.dubizzle.com"


def test_search_answers_one_result_per_request_in_order(monkeypatch):
    _use(monkeypatch, _results([{"id": 1}], [], [{"id": 3}]))
    out = fetch.search([{"indexName": "a"}, {"indexName": "b"}, {"indexName": "c"}])
    assert [r["nbHits"] for r in out] == [1, 0, 1]


def test_search_falls_back_to_the_search_host_with_the_published_key(monkeypatch):
    monkeypatch.setattr(config, "MAX_RETRIES", 3)
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)

    def rule(method, url, n):
        return _Resp(403, "blocked") if "algolia.dubizzle.com" in url else _results([{"id": 7}])
    sess = _use(monkeypatch, rule=rule)
    assert fetch.search_one({"indexName": "motors.com"})["hits"] == [{"id": 7}]
    assert [("algolia.dubizzle.com" in c["url"]) for c in sess.calls] == [True, True, True, False]
    last = sess.calls[-1]
    assert last["url"].startswith(f"https://{config.DUBIZZLE_ALGOLIA_APP.lower()}-dsn.algolia.net/1/indexes/*/queries")
    assert last["headers"]["x-algolia-api-key"] == config.DUBIZZLE_ALGOLIA_KEY
    assert last["headers"]["x-algolia-application-id"] == config.DUBIZZLE_ALGOLIA_APP


def test_search_raises_the_first_error_when_both_hosts_fail(monkeypatch):
    monkeypatch.setattr(config, "MAX_RETRIES", 2)
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)
    sess = _use(monkeypatch, _Resp(503, "down"))
    with pytest.raises(fetch.DubizzleUpstreamError, match="HTTP 503"):
        fetch.search_one({"indexName": "motors.com"})
    assert len(sess.calls) == 3                             # two tries of the proxy, one of the search host


def test_a_filter_the_search_refuses_is_a_bad_request_and_is_not_retried(monkeypatch):
    sess = _use(monkeypatch, _Resp(400, json.dumps({"message": "filters: Different types are not allowed in the same OR.",
                                                    "status": 400})))
    with pytest.raises(fetch.DubizzleBadRequest, match="Different types are not allowed"):
        fetch.search_one({"indexName": "all.com"}, "listing lookup")
    assert len(sess.calls) == 1


def test_search_checks_the_shape_of_the_answer(monkeypatch):
    monkeypatch.setattr(config, "MAX_RETRIES", 1)
    _use(monkeypatch, _results([{"id": 1}]))
    with pytest.raises(fetch.DubizzleUpstreamError):
        fetch.search([{"indexName": "a"}, {"indexName": "b"}])           # two asked, one answered
    _use(monkeypatch, _Resp(200, raw("refused_interstitial.html")))
    with pytest.raises(fetch.DubizzleBlocked, match="non-JSON"):
        fetch.search_one({"indexName": "a"})


# ---- one cookie, one token, what goes out with them ---------------------------------

def test_one_mint_and_one_sign_in_serve_every_call(box, monkeypatch):
    sess = _use(monkeypatch, rule=_api())
    for _ in range(5):
        assert fetch.fetch_listing("motors", UUID) == {"ok": True}
    assert fetch.fetch_business("b-1") == {"ok": True}
    assert box.mints == [None]                              # the box's own IP, once
    assert [c["url"] for c in sess.calls if c["method"] == "POST"] == ["https://uae.dubizzle.com/en/auth/login/v6/"]
    assert set(_cookies_sent(sess)) == {"reese84=cookie-1"}
    assert {c["headers"]["x-access-token"] for c in sess.calls if c["method"] == "GET"} == {"jwt-1"}


def test_the_sign_in_call_goes_out_as_the_page_sends_it(box, monkeypatch):
    sess = _use(monkeypatch, rule=_api())
    fetch.fetch_agent("lorana-properties-191110")
    login = next(c for c in sess.calls if c["method"] == "POST")
    assert login["data"] == "{}" and login["headers"]["x-access-token"] == "undefined"
    assert login["headers"]["cookie"] == "reese84=cookie-1" and login["headers"]["origin"] == "https://uae.dubizzle.com"


def test_the_surfaces_ask_the_right_links(box, monkeypatch):
    sess = _use(monkeypatch, rule=_api())
    home = "https://dubai.dubizzle.com/property-for-rent/residential/apartmentflat/2026/11/17/x-2-605098/"
    fetch.fetch_listing("classified", UUID)
    fetch.fetch_listing_profile(3202, UUID)
    fetch.fetch_property(home)
    fetch.fetch_agent("lorana-properties-191110")
    fetch.fetch_agency("lorana-properties-300393")
    fetch.fetch_project("emaar/the-oasis")
    fetch.fetch_seller("s-1")
    fetch.fetch_seller("s-1", 3)
    fetch.fetch_business("b-1")
    fetch.fetch_business_reviews("b-1")
    fetch.fetch_business_reviews("b-1", "cD0y+MQ==")
    site = "https://uae.dubizzle.com"
    assert [c["url"] for c in sess.calls if c["method"] == "GET"] == [
        f"{site}/classified/svc/buyer/api/v2/listings/{UUID}/",
        f"{site}/svc/buyer/api/v1/listings/3202/{UUID}/listing-profile/",
        # a property is asked on its own city's host, by the path of its page
        "https://dubai.dubizzle.com/en/property-for-rent/dpv/svc/legacy/api/v3/listing/property-for-rent/residential/"
        "apartmentflat/2026/11/17/x-2-605098/",
        f"{site}/en/property-for-rent/svc/bayut/api/v1/agent_profile/lorana-properties-191110/",
        f"{site}/en/property-for-sale/dpv/svc/agency/api/v1/lorana-properties-300393/",
        f"{site}/en/property-for-sale/dpv/svc/projects/api/v1/new-project/emaar/the-oasis/",
        f"{site}/all/svc/buyer/api/v1/seller-profile/s-1/",
        f"{site}/all/svc/buyer/api/v1/seller-profile/s-1/?page=3",
        f"{site}/svc/user/api/v1/businesses/public/b-1/",
        f"{site}/svc/user/user-ratings/?business_uuid=b-1&reviewed_as=all",
        f"{site}/svc/user/user-ratings/?business_uuid=b-1&reviewed_as=all&cursor=cD0y%2BMQ%3D%3D",
    ]
    assert sess.calls[3]["headers"]["referer"] == "https://dubai.dubizzle.com/"


# ---- the cookie's budget and pace ---------------------------------------------------

def test_a_cookie_is_replaced_when_its_uses_are_spent(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES", 4)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    sess = _use(monkeypatch, rule=_api())
    for _ in range(7):
        fetch.fetch_business("b-1")
    # the sign-in spends the first use of cookie 1: 3 calls ride it, then cookie 2
    assert _cookies_sent(sess) == ["reese84=cookie-1"] * 3 + ["reese84=cookie-2"] * 4
    assert len(box.mints) == 2


def test_a_burst_spreads_over_the_slots_instead_of_spending_one_cookie(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES_PER_MINUTE", 3)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 2)
    sess = _use(monkeypatch, rule=_api())
    for _ in range(5):
        fetch.fetch_business("b-1")
    sent = _cookies_sent(sess)
    assert sent[:2] == ["reese84=cookie-1"] * 2            # with the sign-in: three calls of cookie 1 in this minute
    assert sent[2:] == ["reese84=cookie-2"] * 3            # the next three ride a second cookie
    assert len(box.mints) == 2


def test_past_every_slots_pace_the_least_used_cookie_carries_on(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES_PER_MINUTE", 2)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 2)
    sess = _use(monkeypatch, rule=_api())
    for _ in range(8):
        fetch.fetch_business("b-1")
    assert len(box.mints) == 2                              # never more cookies than slots
    sent = _cookies_sent(sess)
    assert abs(sent.count("reese84=cookie-1") - sent.count("reese84=cookie-2")) <= 2


def _burst(monkeypatch, slots=4, pace=8):
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", slots)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES_PER_MINUTE", pace)


def _picks(n):
    """`n` picks none of whose calls has got its cookie yet -> how many each slot took."""
    took = [fetch._pick_slot() for _ in range(n)]
    return {slot: took.count(slot) for slot in sorted(set(took))}


def test_picks_made_together_count_before_their_calls_do(box, monkeypatch):
    # the calls of a burst pick before any of them has its cookie: each pick must count in the next one's choice
    _burst(monkeypatch)
    first = fetch._cookie()                                 # a live cookie in slot 0 with one call this minute
    assert len(box.mints) == 1
    assert _picks(20) == {"0": 7, "1": 8, "2": 5}           # slot 0 up to its pace, then the empty ones in turn
    assert _picks(11) == {"2": 3, "3": 8}
    assert {slot: fetch._waiting[slot] + (len(first.calls) if slot == "0" else 0) for slot in "0123"} == {
        "0": 8, "1": 8, "2": 8, "3": 8}                     # 32 calls: no slot above its pace
    assert _picks(4) == {"0": 1, "1": 1, "2": 1, "3": 1}    # past every pace: the least used, in turn


def test_a_cold_burst_does_not_ride_one_cookie(box, monkeypatch):
    # no cookie yet and a mint that takes a while: 20 calls that arrive together wait on three slots, not on slot 0
    _burst(monkeypatch)
    real, go, lock = fetch.browser_client.mint, threading.Event(), threading.Lock()

    def slow_mint(site, proxy=None, variant=""):
        assert go.wait(10)
        with lock:
            return real(site, proxy=proxy, variant=variant)
    monkeypatch.setattr(fetch.browser_client, "mint", slow_mint)
    got, errors = [], []

    def call():
        try:
            got.append(fetch._cookie())
        except Exception as e:                              # pragma: no cover - shown by the assert below
            errors.append(e)
    threads = [threading.Thread(target=call) for _ in range(20)]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 10
    while sum(fetch._waiting.values()) < 20 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert dict(fetch._waiting) == {"0": 8, "1": 8, "2": 4}
    go.set()
    for thread in threads:
        thread.join(10)
    assert errors == [] and len(got) == 20
    assert len(box.mints) == 3                              # one mint a slot, shared by the calls that waited on it
    assert sorted(len(cookie.calls) for cookie in {id(c): c for c in got}.values()) == [4, 8, 8]
    assert not any(fetch._waiting.values())                 # every pick ended on the cookie it got


def test_a_pick_that_gets_no_cookie_gives_its_place_back(box, monkeypatch):
    _burst(monkeypatch, pace=2)
    _use(monkeypatch, rule=_api())
    box.fail = BoxRefused("dubizzle/mint: 502 challenge not cleared in 40s")
    for _ in range(5):                                      # the first asks the box, the rest are refused by the pause
        with pytest.raises(fetch.DubizzleBlocked, match="cookie mint failed"):
            fetch._cookie()
    assert not any(fetch._waiting.values())

    def over_budget(slot):
        raise identity_pool.MintBudgetExceeded("dubizzle: 8 mints in the last minute")
    with monkeypatch.context() as patch:
        patch.setattr(fetch._cookies, "get", over_budget)
        fetch._mint_failure.update(at=None, error="")
        for _ in range(5):
            with pytest.raises(fetch.DubizzleBusy):
                fetch._cookie()
    assert not any(fetch._waiting.values())
    box.fail = None                                         # none of the ten left slot 0 looking busy
    assert fetch._cookie().key == "0" and len(box.mints) == 1


def test_a_pick_counts_on_the_cookie_it_got_not_the_one_it_saw(box, monkeypatch):
    # the cookie a pick saw can be gone by the time its call gets one: the pool hands out its successor
    _burst(monkeypatch, slots=1)
    first = [fetch._cookie(), fetch._cookie()]
    slot = fetch._pick_slot()                               # sees the first cookie ...
    assert fetch._cookies.retire(first[0])                  # ... which is refused before the call gets it
    second = fetch._cookies.get(slot)
    fetch._settle(slot, second)
    assert first[0] is first[1] is not second
    assert (len(first[0].calls), len(second.calls)) == (2, 1) and not any(fetch._waiting.values())


def test_a_quiet_service_rides_one_cookie(box, monkeypatch):
    _burst(monkeypatch)
    sess = _use(monkeypatch, rule=_api())
    for _ in range(6):                                      # with the sign-in: seven calls, under the pace of 8
        fetch.fetch_business("b-1")
    assert _cookies_sent(sess) == ["reese84=cookie-1"] * 6 and len(box.mints) == 1
    fetch.fetch_business("b-1")                             # the eighth call of the minute is the cookie's last
    fetch.fetch_business("b-1")
    assert _cookies_sent(sess)[-2:] == ["reese84=cookie-1", "reese84=cookie-2"]
    assert not any(fetch._waiting.values())


def test_a_refused_cookie_is_retired_and_the_retry_rides_a_new_one(box, monkeypatch):
    refused = _Resp(200, raw("refused_interstitial.html"))
    sess = _use(monkeypatch, rule=_api(lambda n: refused if n == 2 else _Resp()))
    assert fetch.fetch_business("b-1") == {"ok": True}
    assert _cookies_sent(sess) == ["reese84=cookie-1", "reese84=cookie-2"]
    assert len(box.mints) == 2


def test_a_refusal_on_every_try_surfaces_as_blocked(box, monkeypatch):
    sess = _use(monkeypatch, rule=_api(_Resp(403, raw("refused_api_403.html"))))
    with pytest.raises(fetch.DubizzleBlocked, match="refused on business b-1"):
        fetch.fetch_business("b-1")
    assert len(_cookies_sent(sess)) == config.MAX_RETRIES and len(box.mints) == config.MAX_RETRIES
    assert issubclass(fetch.DubizzleBlocked, Blocked)


@pytest.mark.parametrize("error", [BoxUnavailable("box down"), BoxRefused("dubizzle/mint: 502 challenge not cleared")])
def test_a_failed_mint_is_blocked_and_nothing_is_sent(box, monkeypatch, error):
    box.fail = error
    sess = _use(monkeypatch, rule=_api())
    with pytest.raises(fetch.DubizzleBlocked, match="cookie mint failed"):
        fetch.fetch_business("b-1")
    assert sess.calls == []


def test_after_a_failed_mint_the_box_is_not_asked_again_for_a_while(box, monkeypatch):
    asked = []
    real = fetch.browser_client.mint

    def mint(site, proxy=None, variant=""):
        asked.append(site)
        return real(site, proxy=proxy, variant=variant)
    monkeypatch.setattr(fetch.browser_client, "mint", mint)
    box.fail = BoxRefused("dubizzle/mint: 502 challenge not cleared in 40s")
    sess = _use(monkeypatch, rule=_api())
    with pytest.raises(fetch.DubizzleBlocked, match="the box is asked again after 60 s: BoxRefused"):
        fetch.fetch_business("b-1")
    assert len(asked) == 1 and sess.calls == []             # three tries of the call, one mint asked of the box
    with pytest.raises(fetch.DubizzleBlocked, match="cookie mint failed"):
        fetch.fetch_business("b-2")
    assert len(asked) == 1
    # the pause over: the box is asked again, and its cookie serves
    box.fail = None
    fetch._mint_failure["at"] -= 61
    assert fetch.fetch_business("b-1") == {"ok": True}
    assert len(asked) == 2 and len(box.mints) == 1


def test_a_failed_mint_does_not_stop_a_cookie_that_still_serves(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    sess = _use(monkeypatch, rule=_api())
    assert fetch.fetch_business("b-1") == {"ok": True}
    fetch._mint_failure.update(at=time.monotonic(), error="BoxRefused: x")
    assert fetch.fetch_business("b-1") == {"ok": True}      # the live cookie carries on
    assert len(box.mints) == 1 and len(_cookies_sent(sess)) == 2


def test_the_callers_that_waited_on_a_failed_mint_do_not_ask_the_box_again(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    asked, gate = [], threading.Event()

    def mint(site, proxy=None, variant=""):
        asked.append(site)
        gate.wait(5)
        raise BoxRefused("dubizzle/mint: 502 challenge not cleared in 40s")
    monkeypatch.setattr(fetch.browser_client, "mint", mint)
    errors = []

    def call():
        try:
            fetch._cookie()
        except Exception as e:
            errors.append(e)
    threads = [threading.Thread(target=call) for _ in range(6)]
    [t.start() for t in threads]
    deadline = time.monotonic() + 5
    while (not asked or fetch._waiting["0"] < 6) and time.monotonic() < deadline:
        time.sleep(0.01)
    gate.set()
    [t.join(10) for t in threads]
    assert len(asked) == 1                                  # the five that waited took the failure, not the box
    assert len(errors) == 6 and all(isinstance(e, fetch.DubizzleBlocked) for e in errors)
    assert not +fetch._waiting


def test_the_callers_that_waited_on_a_failed_mint_are_blocked_when_the_minute_is_spent_too(box, monkeypatch):
    # the pool counts its minute before the pause is looked at: the failed mint spent the minute, and the callers
    # that waited on it are in the pause all the same (Blocked), not told to come back in 20 s (Busy)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_MINUTE", 1)
    asked, gate = [], threading.Event()

    def mint(site, proxy=None, variant=""):
        asked.append(site)
        gate.wait(5)
        raise BoxRefused("dubizzle/mint: 502 challenge not cleared in 40s")
    monkeypatch.setattr(fetch.browser_client, "mint", mint)
    errors = []

    def call():
        try:
            fetch._cookie()
        except Exception as e:
            errors.append(e)
    first = threading.Thread(target=call)
    first.start()
    deadline = time.monotonic() + 5
    while not asked and time.monotonic() < deadline:
        time.sleep(0.01)
    rest = [threading.Thread(target=call) for _ in range(5)]    # these find the mint in flight and wait on it
    [t.start() for t in rest]
    while fetch._waiting["0"] < 6 and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.1)
    gate.set()
    [t.join(10) for t in [first] + rest]
    assert len(asked) == 1
    assert len(errors) == 6 and all(isinstance(e, fetch.DubizzleBlocked) for e in errors), errors
    assert sum("the box is asked again after 60 s: BoxRefused" in str(e) for e in errors) == 5
    assert not +fetch._waiting


def test_a_failed_mint_ahead_starts_the_pause_too(box, monkeypatch):
    box.fail = BoxUnavailable("box busy")
    with pytest.raises(BoxUnavailable):
        fetch._mint("0", None)                              # what the pool's background mint runs
    with pytest.raises(fetch.MintPaused, match="the box is asked again after 60 s: BoxUnavailable: box busy"):
        fetch._mint("0", None)
    assert len(fetch._mint_times) == 1                      # the paused one was not charged to the hour


def test_when_the_box_fails_a_live_cookie_of_another_slot_carries_the_call(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES_PER_MINUTE", 2)
    asked = []
    real = fetch.browser_client.mint

    def mint(site, proxy=None, variant=""):
        asked.append(site)
        return real(site, proxy=proxy, variant=variant)
    monkeypatch.setattr(fetch.browser_client, "mint", mint)
    sess = _use(monkeypatch, rule=_api())
    assert fetch.fetch_business("b-1") == {"ok": True}      # slot 0: the call and the sign-in, its pace for the minute
    box.fail = BoxRefused("dubizzle/mint: 502 challenge not cleared in 40s")
    assert fetch.fetch_business("b-1") == {"ok": True}      # slot 1's mint fails: cookie 1 carries the call
    assert len(asked) == 2
    for _ in range(3):
        assert fetch.fetch_business("b-1") == {"ok": True}  # and in the pause the box is not asked
    assert len(asked) == 2 and box.mints == [None]
    assert set(_cookies_sent(sess)) == {"reese84=cookie-1"}
    assert not +fetch._waiting


def test_a_spent_mint_budget_answers_busy_with_retry_after(box, monkeypatch):
    def over_budget(slot):
        raise identity_pool.MintBudgetExceeded("dubizzle: 8 mints in the last minute")
    monkeypatch.setattr(fetch._cookies, "get", over_budget)
    sess = _use(monkeypatch, rule=_api())
    with pytest.raises(fetch.DubizzleBusy) as caught:
        fetch.fetch_business("b-1")
    assert isinstance(caught.value, Unavailable) and caught.value.retry_after >= 1
    assert sess.calls == []                                 # raised at once: not retried, nothing sent


# ---- the whole cookie set of a mint -------------------------------------------------

def test_a_call_carries_every_cookie_the_boxs_browser_held_for_the_site(box, monkeypatch):
    def mint(site, proxy=None, variant=""):
        box.mints.append(proxy)
        return {"tokens": {"reese84": "r-token"},
                "cookies": [{"name": "incap_ses_333_2413658", "value": "ses", "domain": ".dubizzle.com"},
                            {"name": "reese84", "value": "r-jar", "domain": ".dubizzle.com"},
                            {"name": "nlbi_2413658", "value": "nlbi", "domain": "dubai.dubizzle.com"},
                            {"name": "NID", "value": "google", "domain": ".google.com"},
                            {"name": "empty", "value": "", "domain": ".dubizzle.com"},
                            {"name": "ias", "value": "1"}]}                         # no domain: the page's own
    monkeypatch.setattr(fetch.browser_client, "mint", mint)
    sess = _use(monkeypatch, rule=_api())
    assert fetch.fetch_business("b-1") == {"ok": True}
    header = "incap_ses_333_2413658=ses; reese84=r-token; nlbi_2413658=nlbi; ias=1"
    assert set(_cookies_sent(sess)) == {header}                 # the API call
    assert set(_cookies_sent(sess, "POST")) == {header}         # and the token call
    sess.calls.clear()
    monkeypatch.setattr(fetch, "api_get", lambda url, label: (_ for _ in ()).throw(fetch.DubizzleBlocked("x")))
    page = _Resp(200, fetch.NEXT_DATA_OPEN + json.dumps({"props": {"pageProps": {"reduxWrapperActionsGIPP": [
        {"type": fetch.SECTION_ACTION, "payload": {"listing": {}}}]}}}) + "</script>")
    sess.answers = [page]
    sess.rule = None
    assert fetch.fetch_listing("motors", UUID, LINK) == {"listing": {}}
    assert _cookies_sent(sess) == [header]                      # and a page


def test_the_cookie_of_a_mint():
    assert fetch._cookie_of({"tokens": {"reese84": "a"}, "cookies": []}) == "reese84=a"
    assert fetch._cookie_of({"tokens": {}, "cookies": [{"name": "reese84", "value": "b", "domain": ".dubizzle.com"}]}) == "reese84=b"
    assert fetch._cookie_of({"cookies": [{"name": "nlbi_1", "value": "n", "domain": ".dubizzle.com"}]}) is None
    assert fetch._cookie_of({}) is None


def test_a_mint_without_the_reese84_cookie_is_blocked_and_nothing_is_sent(box, monkeypatch):
    monkeypatch.setattr(fetch.browser_client, "mint", lambda site, proxy=None, variant="": {
        "tokens": {}, "cookies": [{"name": "nlbi_2413658", "value": "n", "domain": ".dubizzle.com"}]})
    sess = _use(monkeypatch, rule=_api())
    with pytest.raises(fetch.DubizzleBlocked, match="without a reese84 cookie"):
        fetch.fetch_business("b-1")
    assert sess.calls == []


# ---- the hour's mints ---------------------------------------------------------------

def test_past_the_hours_mints_a_call_answers_busy_at_once_and_the_box_is_not_asked(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_HOUR", 2)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES", 2)
    sess = _use(monkeypatch, rule=_api())
    for _ in range(3):                                          # cookie 1: the call and the sign-in; cookie 2: two calls
        assert fetch.fetch_business("b-1") == {"ok": True}
    assert len(box.mints) == 2
    sent = len(sess.calls)
    started = time.monotonic()
    with pytest.raises(fetch.DubizzleBusy) as caught:
        fetch.fetch_business("b-1")
    assert time.monotonic() - started < 1                       # no wait
    assert isinstance(caught.value, Unavailable)
    assert caught.value.retry_after == fetch.MAX_RETRY_AFTER    # the next mint is free in about an hour: capped
    assert "2 cookie mints in the last hour" in str(caught.value)
    assert len(box.mints) == 2 and len(sess.calls) == sent      # the box was not asked, nothing was sent
    # the mints age out of the hour: the next call mints again
    fetch._mint_times[0] -= 3601
    assert fetch.fetch_business("b-1") == {"ok": True}
    assert len(box.mints) == 3


def test_the_wait_a_busy_call_is_told_is_the_time_to_the_next_free_mint(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_HOUR", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES", 2)
    _use(monkeypatch, rule=_api())
    assert fetch.fetch_business("b-1") == {"ok": True}
    fetch._mint_times[0] -= 3500                                # that mint is 100 s short of an hour old
    with pytest.raises(fetch.DubizzleBusy) as caught:
        fetch.fetch_business("b-1")
    assert 95 <= caught.value.retry_after <= 100


def test_every_busy_call_is_told_the_hours_wait_whatever_the_minute_counts(box, monkeypatch):
    # the pool counts its minute first, and the tries the hour turns away count in it: past the minute's mints a
    # call used to be told "retry in 20 s" with the next mint most of an hour away
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_HOUR", 1)
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_MINUTE", 2)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES", 2)
    sess = _use(monkeypatch, rule=_api())
    assert fetch.fetch_business("b-1") == {"ok": True}
    fetch._mint_times[0] -= 3500                                # that mint is 100 s short of an hour old
    sent = len(sess.calls)
    for _ in range(5):
        with pytest.raises(fetch.DubizzleBusy) as caught:
            fetch.fetch_business("b-1")
        assert 95 <= caught.value.retry_after <= 100
        assert "1 cookie mints in the last hour" in str(caught.value)
    assert len(box.mints) == 1 and len(sess.calls) == sent      # the box was not asked, nothing was sent
    assert len(fetch._mint_times) == 1                          # and asking charged nothing to the hour


def test_a_spent_minute_alone_answers_busy_for_a_short_while(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_MINUTE", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES", 2)
    _use(monkeypatch, rule=_api())
    assert fetch.fetch_business("b-1") == {"ok": True}          # the call and the sign-in: the cookie is spent
    with pytest.raises(fetch.DubizzleBusy) as caught:           # the minute's one mint is spent, the hour's are not
        fetch.fetch_business("b-1")
    assert caught.value.retry_after == 20 and len(box.mints) == 1


def test_a_failed_mint_counts_in_the_hour(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_HOUR", 3)
    monkeypatch.setattr(config, "DUBIZZLE_MINT_FAILURE_PAUSE", 0)
    box.fail = BoxRefused("challenge not cleared in 40s")
    sess = _use(monkeypatch, rule=_api())
    with pytest.raises(fetch.DubizzleBlocked):                  # three tries, three refused mints
        fetch.fetch_business("b-1")
    assert len(fetch._mint_times) == 3
    box.fail = None
    with pytest.raises(fetch.DubizzleBusy):
        fetch.fetch_business("b-1")
    assert box.mints == [] and sess.calls == []


def test_with_the_hours_mints_spent_a_live_cookie_of_another_slot_carries_the_call(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_HOUR", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES_PER_MINUTE", 2)
    sess = _use(monkeypatch, rule=_api())
    assert fetch.fetch_business("b-1") == {"ok": True}          # slot 0: the call and the sign-in, its pace for the minute
    for _ in range(4):                                          # slot 1 would mint: the hour has no mint left
        assert fetch.fetch_business("b-1") == {"ok": True}
    assert box.mints == [None]
    assert set(_cookies_sent(sess)) == {"reese84=cookie-1"}
    assert not +fetch._waiting                                  # every pick gave its place back


def test_no_hourly_cap_when_the_knob_is_zero(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_MINTS_PER_HOUR", 0)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_SLOTS", 1)
    monkeypatch.setattr(config, "DUBIZZLE_COOKIE_USES", 1)
    _use(monkeypatch, rule=_api())
    for _ in range(5):
        assert fetch.fetch_business("b-1") == {"ok": True}
    assert len(box.mints) >= 5


# ---- the access token ---------------------------------------------------------------

def test_a_token_the_api_refuses_is_dropped_and_asked_again(box, monkeypatch):
    expired = _Resp(401, json.dumps({"detail": "Invalid JWT"}))
    tokens = iter(["jwt-1", "jwt-2"])

    def rule(method, url, n):
        if url.endswith(fetch.LOGIN_PATH):
            return _Resp(200, json.dumps({"access_token": next(tokens)}))
        return expired if sum(1 for c in sess.calls if c["method"] == "GET") == 1 else _Resp()
    sess = _use(monkeypatch, rule=rule)
    assert fetch.fetch_business("b-1") == {"ok": True}
    assert [c["headers"]["x-access-token"] for c in sess.calls if c["method"] == "GET"] == ["jwt-1", "jwt-2"]


def test_a_locked_sign_in_goes_out_once_through_the_fallback_exit(box, monkeypatch):
    other = _Session(_Resp(200, json.dumps({"access_token": "jwt-far"})))
    asked = []

    def exit_session(name, impersonate=None):
        asked.append(name)
        return other
    monkeypatch.setattr(fetch.egress, "exit_session", exit_session)
    locked = _Resp(423, json.dumps({"error": "You have reached the maximum number of login attempts, please try again "
                                             "in 5 minutes."}))
    sess = _use(monkeypatch, rule=lambda method, url, n: locked if url.endswith(fetch.LOGIN_PATH) else _Resp())
    assert fetch.fetch_business("b-1") == {"ok": True}
    assert asked == ["datacenter:isp"] and len(other.calls) == 1
    assert other.calls[0]["headers"]["cookie"] == "reese84=cookie-1"
    assert sess.calls[-1]["headers"]["x-access-token"] == "jwt-far"


def test_a_locked_sign_in_without_a_fallback_is_blocked(box, monkeypatch):
    monkeypatch.setattr(config, "DUBIZZLE_LOGIN_FALLBACK_EXIT", None)
    _use(monkeypatch, _Resp(423, '{"error": "maximum number of login attempts"}'))
    with pytest.raises(fetch.DubizzleBlocked, match="HTTP 423 on the token call"):
        fetch.fetch_business("b-1")


def test_a_refused_sign_in_retires_the_cookie(box, monkeypatch):
    refused = _Resp(200, raw("refused_interstitial.html"))

    def rule(method, url, n):
        if url.endswith(fetch.LOGIN_PATH):
            return refused if n == 1 else _Resp(200, TOKEN)
        return _Resp()
    sess = _use(monkeypatch, rule=rule)
    assert fetch.fetch_business("b-1") == {"ok": True}
    assert _cookies_sent(sess, "POST") == ["reese84=cookie-1", "reese84=cookie-2"]


# ---- the API's own errors -----------------------------------------------------------

@pytest.mark.parametrize("name", ["listing_not_found.json", "property_not_found.json", "agent_not_found.json"])
def test_the_apis_404_is_not_found_and_is_not_retried(box, monkeypatch, name):
    sess = _use(monkeypatch, rule=_api(_Resp(404, raw(name))))
    with pytest.raises(fetch.DubizzleNotFound) as caught:
        fetch.fetch_agent("nobody-1")
    assert isinstance(caught.value, NotFound)
    assert len(_cookies_sent(sess)) == 1


@pytest.mark.parametrize("status,body,error", [
    (401, {"detail": "Authentication credentials were not provided."}, fetch.DubizzleSignInOnly),
    (403, {"description": "This service is not available in your country."}, fetch.DubizzleSignInOnly),
    (400, {"detail": "Invalid cursor"}, fetch.DubizzleBadRequest),
])
def test_errors_that_are_never_retried(box, monkeypatch, status, body, error):
    sess = _use(monkeypatch, rule=_api(_Resp(status, json.dumps(body))))
    with pytest.raises(error):
        fetch.fetch_listing_profile(854, UUID)
    assert len(_cookies_sent(sess)) == 1 and len(box.mints) == 1


@pytest.mark.parametrize("status,body,error", [
    (500, "oops", fetch.DubizzleUpstreamError),
    (429, "slow down", fetch.DubizzleBlocked),
    (403, '{"detail": "Forbidden"}', fetch.DubizzleBlocked),
    (200, "<html>not json</html>", fetch.DubizzleBlocked),
])
def test_errors_that_are_retried(box, monkeypatch, status, body, error):
    sess = _use(monkeypatch, rule=_api(_Resp(status, body)))
    with pytest.raises(error):
        fetch.fetch_business("b-1")
    assert len(_cookies_sent(sess)) == config.MAX_RETRIES


def test_a_dropped_connection_is_an_upstream_error(box, monkeypatch):
    sess = _use(monkeypatch, rule=_api(lambda n: ConnectionError("reset") if n == 2 else _Resp()))
    assert fetch.fetch_business("b-1") == {"ok": True}      # the retry got through
    assert len(_cookies_sent(sess)) == 2


# ---- pages: the fallback of a listing's API call ------------------------------------

def _page(action, payload):
    data = {"props": {"pageProps": {"reduxWrapperActionsGIPP": [{"type": "other/fulfilled", "payload": {}},
                                                                {"type": action, "payload": payload}]}}}
    return ('<html><head><title>TANK 500 | dubizzle</title></head><body>'
            f'{fetch.NEXT_DATA_OPEN}{json.dumps(data)}</script></body></html>')


def test_next_data_and_page_payload():
    html = _page(fetch.SECTION_ACTION, {"listing": {"uuid": UUID}})
    assert fetch.page_payload(fetch.next_data(html), fetch.SECTION_ACTION) == {"listing": {"uuid": UUID}}
    assert fetch.page_payload(fetch.next_data(html), fetch.PROPERTY_ACTION) is None
    assert fetch.next_data("<html></html>") is None
    assert fetch.next_data(fetch.NEXT_DATA_OPEN + "{broken</script>") is None
    assert fetch.page_payload(None, fetch.SECTION_ACTION) is None


def test_a_listing_is_read_from_its_page_when_the_api_keeps_failing(box, monkeypatch):
    page = _Resp(200, _page(fetch.SECTION_ACTION, {"listing": {"uuid": UUID}}))

    def rule(method, url, n):
        if url.endswith(fetch.LOGIN_PATH):
            return _Resp(200, TOKEN)
        return page if url == LINK else _Resp(500, "oops")
    sess = _use(monkeypatch, rule=rule)
    assert fetch.fetch_listing("motors", UUID, LINK) == {"listing": {"uuid": UUID}}
    pages = [c for c in sess.calls if c["url"] == LINK]
    assert len(pages) == 1 and pages[0]["headers"]["sec-fetch-dest"] == "document"
    assert "x-access-token" not in pages[0]["headers"] and pages[0]["headers"]["cookie"].startswith("reese84=")


def test_without_a_link_the_api_error_surfaces(box, monkeypatch):
    _use(monkeypatch, rule=_api(_Resp(500, "oops")))
    with pytest.raises(fetch.DubizzleUpstreamError, match="HTTP 500"):
        fetch.fetch_listing("motors", UUID)


def test_a_listing_the_api_does_not_have_is_not_asked_of_the_page(box, monkeypatch):
    sess = _use(monkeypatch, rule=_api(_Resp(404, raw("listing_not_found.json"))))
    with pytest.raises(fetch.DubizzleNotFound):
        fetch.fetch_listing("motors", UUID, LINK)
    assert LINK not in [c["url"] for c in sess.calls]


def test_the_sites_not_found_page_is_not_found(box, monkeypatch):
    not_found = "<html><head>" + fetch.NOT_FOUND_TITLE + "</head><body>" + "x" * 30000 + "</body></html>"
    _use(monkeypatch, _Resp(200, not_found))
    with pytest.raises(fetch.DubizzleNotFound):
        fetch.page_get(LINK, fetch.SECTION_ACTION, "listing x")
    _use(monkeypatch, _Resp(404, "gone"))
    with pytest.raises(fetch.DubizzleNotFound):
        fetch.page_get(LINK, fetch.SECTION_ACTION, "listing x")


def test_a_page_without_its_data_is_an_upstream_error(box, monkeypatch):
    _use(monkeypatch, _Resp(200, "<html><head><title>TANK 500</title></head><body>" + "x" * 30000 + "</body></html>"))
    with pytest.raises(fetch.DubizzleUpstreamError, match="carries no data"):
        fetch.page_get(LINK, fetch.SECTION_ACTION, "listing x")
