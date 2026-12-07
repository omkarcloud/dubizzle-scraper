"""The /dubizzle/* endpoint functions (route_glue's route_table calls them
with the schema's loaded kwargs). Caching lives here (cache.cached_call,
keyed on the validated params), so the routes register uncached.

Two upstreams (dubizzle/fetch.py):

  SEARCH   every list endpoint is one call to the site's search service
           (no cookie). A filter is a clause of its `filters` text, written
           as the site's own pages write it; a sort is another index.
  DETAILS  every details endpoint is one call to the site's JSON API with a
           browser-minted cookie set, two for a motors listing
           whose seller shows a phone number.

A details endpoint takes a listing number, a uuid or a link. The API wants
the uuid (a property: its link), so a number first goes through the search
service's all-site index (`dubizzle.resolve`, cached a day). One number can
belong to two listings of different sections there, which is why each
details endpoint keeps only the rows of its own section.

An empty search page is checked once (`dubizzle.exists`, cached a day): a
make, model, category, place, dealer, agency or developer the site does not
have answers 404 instead of an empty page.
"""
import calendar
from datetime import datetime

from cache import DontCache, cached_call

import config
from scraper_errors import UpstreamError
from scraper_utils.values import as_list, g, to_int
from dubizzle import cache_config as ttl
from dubizzle import fetch, parsers, refs, tables
from dubizzle.fetch import DubizzleBadRequest, DubizzleNotFound, DubizzleSignInOnly

PER_PAGE = 50               # rows per search page (the site shows 25; its search serves up to 333 cars / 1,000 others)
LOOKUP_ROWS = 1000          # one call answers every id of a lookup (300 ids were tried), also where two rows share a number
SUGGESTIONS = 10
LOCATIONS = 20
SELLER_LISTINGS = 12        # listings a seller profile serves per page (a seller of 50: 12 on pages 1 and 2, 2026-12-05)
ALL_UAE = 4                 # the agent directory's "All Cities (UAE)": the city id of an agent's country-wide record

# first segment of a listing's category path -> the details endpoint that serves it
DETAILS_OF = {
    "motors": "/dubizzle/cars/details",
    "classified": "/dubizzle/classifieds/details",
    "community": "/dubizzle/classifieds/details",
    "jobs": "/dubizzle/jobs/details",
    "jobs-wanted": "/dubizzle/jobs/details",
    "property": "/dubizzle/properties/details",
}
SECTIONS_OF = {
    "cars": ("motors",),
    "classifieds": ("classified", "community"),
    "jobs": ("jobs", "jobs-wanted"),
    "properties": ("property",),
}


# ---- the search request ------------------------------------------------------------

def _number(value):
    """50000.0 -> '50000' (the search compares numbers; a whole one is written whole)."""
    value = float(value)
    return str(int(value)) if value == int(value) else repr(value)


def _text(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _is(attribute, value):
    """("site.id":"2"): the row's attribute holds this text."""
    return f'("{attribute}":"{_text(value)}")'


def _eq(attribute, value):
    return f"({attribute}={_number(value)})"


def _cmp(attribute, op, value):
    return f"({attribute}{op}{_number(value)})" if value is not None else None


def _on(attribute):
    return f"({attribute}:true)"


def _any(attribute, values):
    """(bedrooms=1 OR bedrooms=2)"""
    return "(" + " OR ".join(f"{attribute}={_number(v)}" for v in values) + ")" if values else None


def _request(index, filters=(), query=None, page=1, per_page=PER_PAGE):
    """One request of the search service. Highlights and snippets are asked
    off: left on, every row carries a second copy of itself."""
    return {
        "indexName": index,
        "query": query or "",
        "filters": " AND ".join(clause for clause in filters if clause),
        "page": page - 1,
        "hitsPerPage": per_page,
        "attributesToHighlight": [],
        "attributesToSnippet": [],
    }


def _has_rows(index, clause):
    """Does `index` hold any row matching `clause`? A yes is cached a day, a
    no is asked again (the row may be listed tomorrow)."""
    def count(index, clause):
        result = fetch.search_one(_request(index, [clause], per_page=0), "existence check")
        return True if to_int(result.get("nbHits")) else DontCache(False)
    return cached_call("dubizzle.exists", {"index": index, "clause": clause}, count, ttl.EXISTS_CACHE)


def _search(index, parse, page, filters=(), query=None, checks=(), label="search"):
    """One page of `index` -> (rows, pagination). `checks` are
    (index, clause, message): asked only when nothing matched, the first
    whose clause matches no row at all raises DubizzleNotFound(message)."""
    result = fetch.search_one(_request(index, filters, query, page), label)
    if not to_int(result.get("nbHits")):
        for check_index, clause, message in checks:
            if not _has_rows(check_index, clause):
                raise DubizzleNotFound(message)
    return parsers.rows_of(result, parse), parsers.pagination_of(result, page, PER_PAGE)


def _place_check(location_id):
    return (refs.LOCATIONS_INDEX, f"id={location_id}",
            f"dubizzle has no location with the id {location_id} (/dubizzle/locations/autocomplete finds a place's id).")


def _category_check(category):
    return (refs.ALL_INDEX, _is("category_v2.slug_paths", category),
            f"dubizzle has no category '{category}'. Write it as the site's links do, e.g. "
            "classified/mobile-phones-pdas/mobile-phones.")


def _epoch(day):
    """'2026-12-01' -> the unix time of that day's start (UTC)."""
    return calendar.timegm(datetime.strptime(day, "%Y-%m-%d").timetuple())


# ---- cars/search -------------------------------------------------------------------

def _cars_search(query, make, model, city, location_id, min_price, max_price, min_year, max_year,
                 min_kilometers, max_kilometers, seller_type, body_type, fuel_type, transmission, regional_specs,
                 is_new, inspected, has_video, has_360_view, export_only, first_owner, dealer_id, posted_after,
                 sort, page):
    path = "/".join(part for part in ("motors/used-cars", make, model) if part)
    filters = [
        _is("category_v2.slug_paths", path),
        city and _is("site.id", city),
        location_id and _eq("places.id", location_id),
        _cmp("price", ">=", min_price), _cmp("price", "<=", max_price),
        _cmp("year", ">=", min_year), _cmp("year", "<=", max_year),
        _cmp("kilometers", ">=", min_kilometers), _cmp("kilometers", "<=", max_kilometers),
        seller_type and _is("seller_type", seller_type),
        # body type, fuel, transmission and regional specs are tags of one list on a row
        body_type and _eq("tags", body_type), fuel_type and _eq("tags", fuel_type),
        transmission and _eq("tags", transmission), regional_specs and _eq("tags", regional_specs),
        is_new and "(car_condition:new)",
        inspected and _on("is_inspected_by_dubizzle"),
        has_video and _on("has_video_url"),
        has_360_view and _on("has_view360"),
        export_only and _on("is_export_car"),
        first_owner and _is("details.Badges.en.value", "First Owner"),
        dealer_id and _eq("auto_agent_id", dealer_id),
        posted_after and _cmp("added", ">=", _epoch(posted_after)),
    ]
    checks = []
    if make:
        checks.append((refs.CAR_NAMES_INDEX, f'type:make AND make.slug:"{make}"',
                       f"dubizzle lists no car make '{make}'. Write it as the site's links do: toyota, mercedes-benz."))
    if model:
        checks.append((refs.CAR_NAMES_INDEX, f'type:model AND make.slug:"{make}" AND model.slug:"{model}"',
                       f"dubizzle lists no {make} model '{model}'. Write it as the site's links do: land-cruiser."))
    if location_id:
        checks.append(_place_check(location_id))
    if dealer_id:
        checks.append((refs.ALL_INDEX, f"auto_agent_id={dealer_id}", f"dubizzle has no car dealer with the id {dealer_id}."))
    rows, pagination = _search(refs.CAR_SORTS[sort], parsers.parse_car_row, page, filters, query, checks, "cars search")
    return {"cars": rows, "pagination": pagination}


def cars_search(**data):
    return cached_call("dubizzle.cars_search", data, _cars_search, ttl.SEARCH_CACHE)


# ---- rental-cars/search ------------------------------------------------------------

def _rental_cars_search(query, make, city, min_daily_price, max_daily_price, body_type, fuel_type, transmission,
                        sort, page):
    path = "/".join(part for part in ("motors/rental-cars", make) if part)
    filters = [
        _is("category_v2.slug_paths", path),
        city and _is("site.id", city),
        _cmp("daily_rental_price", ">=", min_daily_price), _cmp("daily_rental_price", "<=", max_daily_price),
        body_type and _eq("tags", body_type), fuel_type and _eq("tags", fuel_type),
        transmission and _eq("tags", transmission),
    ]
    checks = []
    if make:
        checks.append((refs.RENTAL_SORTS["popular"], _is("category_v2.slug_paths", path),
                       f"dubizzle lists no rental cars of the make '{make}'. Write it as the site's links do: toyota."))
    rows, pagination = _search(refs.RENTAL_SORTS[sort], parsers.parse_rental_row, page, filters, query, checks,
                               "rental cars search")
    return {"rental_cars": rows, "pagination": pagination}


def rental_cars_search(**data):
    return cached_call("dubizzle.rental_cars_search", data, _rental_cars_search, ttl.SEARCH_CACHE)


# ---- properties/search -------------------------------------------------------------

def _properties_search(purpose, category, property_type, query, city, location_id, min_price, max_price, bedrooms,
                       bathrooms, furnished, min_size, max_size, listed_by, rent_period, amenities,
                       completion_status, has_video, has_tour, sort, page):
    try:
        section = refs.property_section(purpose, category)
    except ValueError as e:
        raise DubizzleBadRequest(str(e))
    path = f"{section}/{property_type}" if property_type else section
    ids = refs.amenity_ids(purpose)
    filters = [
        _is("categories_v2.slug_paths", path),
        city and f'("city.id"={city})',
        # a row keeps its areas and its building apart: an id of the location search is either
        location_id and f'("neighborhoods.ids"={location_id} OR "building.id"={location_id})',
        _cmp("price", ">=", min_price), _cmp("price", "<=", max_price),
        _any("bedrooms", bedrooms), _any("bathrooms", bathrooms),
        furnished is not None and _is("furnished", "true" if furnished else "false"),
        _cmp("size", ">=", min_size), _cmp("size", "<=", max_size),
        # a row is listed by an agent (AG) or a landlord (LA); a developer's own listing is an agent row with a flag
        listed_by and (_on("is_developer_listing") if listed_by == "DV" else _is("listed_by.value", listed_by)),
        rent_period and _is("rent_is_paid.short_name.en", rent_period),
        completion_status and _is("completion_status", completion_status),
        has_video and _on("has_video_url"),
        has_tour and _on("has_tour_url"),
    ] + [_eq("amenities_v2.id", ids[name]) for name in amenities or ()]
    checks = [_place_check(location_id)] if location_id else []
    rows, pagination = _search(refs.property_index(section, sort), parsers.parse_property_row, page, filters, query,
                               checks, "properties search")
    return {"properties": rows, "pagination": pagination}


def properties_search(**data):
    return cached_call("dubizzle.properties_search", data, _properties_search, ttl.SEARCH_CACHE)


# ---- classifieds/search, jobs/search, listings/search ------------------------------

def _classifieds_search(query, category, city, min_price, max_price, brand_new, verified_seller, sort, page):
    filters = [
        _is("category_v2.slug_paths", category or "classified"),
        city and _is("site.id", city),
        _cmp("price", ">=", min_price), _cmp("price", "<=", max_price),
        brand_new and _is("tag_slugs_v2.age", "brand-new"),
        verified_seller and _on("is_verified_user"),
    ]
    checks = [_category_check(category)] if category else []
    rows, pagination = _search(refs.CLASSIFIED_SORTS[sort], parsers.parse_classified_row, page, filters, query,
                               checks, "classifieds search")
    return {"classifieds": rows, "pagination": pagination}


def classifieds_search(**data):
    return cached_call("dubizzle.classifieds_search", data, _classifieds_search, ttl.SEARCH_CACHE)


def _jobs_search(query, category, city, employment_type, experience, education, salary_range, remote, sort, page):
    filters = [
        _is("category_v2.slug_paths", category or "jobs"),
        city and _is("site.id", city),
        employment_type and _is("required_commitment", employment_type),
        experience is not None and _eq("required_work_experience", experience),
        education is not None and _eq("required_education_level", education),
        salary_range is not None and _eq("salary", salary_range),
        remote and _is("details.Remote Job.en.value", "Yes"),
    ]
    checks = [_category_check(category)] if category else []
    rows, pagination = _search(refs.JOB_SORTS[sort], parsers.parse_job_row, page, filters, query, checks, "jobs search")
    return {"jobs": rows, "pagination": pagination}


def jobs_search(**data):
    return cached_call("dubizzle.jobs_search", data, _jobs_search, ttl.SEARCH_CACHE)


def _listings_search(query, category, city, min_price, max_price, business_id, sort, page):
    filters = [
        category and _is("category_v2.slug_paths", category),
        city and _is("site.id", city),
        _cmp("price", ">=", min_price), _cmp("price", "<=", max_price),
        business_id and _is("business.id", business_id),
    ]
    checks = []
    if category:
        checks.append(_category_check(category))
    if business_id:
        checks.append((refs.ALL_INDEX, _is("business.id", business_id),
                       f"dubizzle has no business with the id {business_id}, or it has no listings."))
    rows, pagination = _search(refs.LISTING_SORTS[sort], parsers.parse_listing_row, page, filters, query, checks,
                               "listings search")
    return {"listings": rows, "pagination": pagination}


def listings_search(**data):
    return cached_call("dubizzle.listings_search", data, _listings_search, ttl.SEARCH_CACHE)


# ---- listings/lookup, and a number -> the listing it names -------------------------

def _lookup_hits(listing_refs):
    """The all-site rows of 'id:<number>' / 'uuid:<32 hex>' refs. Numbers and
    uuids go in two requests of one call (the search refuses a number and a
    text in one OR); the index writes a property's uuid with dashes and every
    other one without, so a uuid is asked both ways."""
    numbers = [ref.split(":", 1)[1] for ref in listing_refs if ref.startswith("id:")]
    uuids = [ref.split(":", 1)[1] for ref in listing_refs if ref.startswith("uuid:")]
    requests = []
    if numbers:
        requests.append(_request(refs.ALL_INDEX, [" OR ".join(f"id={n}" for n in numbers)], per_page=LOOKUP_ROWS))
    if uuids:
        requests.append(_request(refs.ALL_INDEX, [" OR ".join(f'uuid:{u} OR uuid:"{refs.dashed(u)}"' for u in uuids)],
                                 per_page=LOOKUP_ROWS))
    hits, seen = [], set()
    for result in fetch.search(requests, "listing lookup") if requests else ():
        for hit in as_list(result.get("hits")):
            if isinstance(hit, dict) and hit.get("uuid") not in seen:
                seen.add(hit.get("uuid"))
                hits.append(hit)
    return hits


def _section_of_hit(hit):
    return "property" if parsers.is_property_hit(hit) else refs.section_of(parsers.category_path(hit))


def _matches(ref, hit):
    kind, value = ref.split(":", 1)
    if kind == "id":
        return str(hit.get("id")) == value
    return str(hit.get("uuid") or "").replace("-", "") == value


def _listings_lookup(ids):
    hits = _lookup_hits(ids)
    found = [parsers.parse_listing_row(hit) for hit in hits]
    missing = [ref.split(":", 1)[1] for ref in ids if not any(_matches(ref, hit) for hit in hits)]
    return {"count": len(found), "listings": found, "not_found": missing}


def listings_lookup(**data):
    return cached_call("dubizzle.listings_lookup", data, _listings_lookup, ttl.LOOKUP_CACHE)


def _resolve(ref):
    """The listings a number or uuid names: [{id, uuid, link, section}]
    (usually one; two where sections share a number). Nothing found is not
    cached."""
    def find(ref):
        rows = [{"id": to_int(hit.get("id")), "uuid": str(hit.get("uuid") or "").replace("-", ""),
                 "link": parsers.en(hit.get("absolute_url")), "section": _section_of_hit(hit)}
                for hit in _lookup_hits([ref])]
        return rows or DontCache([])
    return cached_call("dubizzle.resolve", {"ref": ref}, find, ttl.RESOLVE_CACHE)


def _wrong_section(value, section, wanted):
    what = {"motors": "a motors listing", "classified": "a classified ad", "community": "a community ad",
            "jobs": "a job", "jobs-wanted": "a job-wanted ad", "property": "a property"}.get(section, "another kind")
    return DubizzleNotFound(f"Listing {value} is {what}, not one of {wanted}: ask {DETAILS_OF.get(section)}.")


def _pick(ref, family):
    """The row of `ref` that belongs to `family` (a key of SECTIONS_OF)."""
    value = ref.split(":", 1)[1]
    found = _resolve(ref)
    if not found:
        raise DubizzleNotFound(f"dubizzle has no listing {value} (it was removed, or the number or uuid is wrong).")
    match = next((row for row in found if row["section"] in SECTIONS_OF[family]), None)
    if match is None:
        raise _wrong_section(value, found[0]["section"], family)
    return match


# ---- cars/details, classifieds/details, jobs/details -------------------------------

def _listing_details(ref, family, parse):
    kind, value = ref.split(":", 1)
    uuid, link = value, None
    if kind == "id":
        row = _pick(ref, family)
        uuid, link = row["uuid"], row["link"]
    try:
        payload = fetch.fetch_listing(SECTIONS_OF[family][0], uuid, link)
    except DubizzleNotFound:
        raise DubizzleNotFound(f"dubizzle has no listing {value} (it was removed, or the number or uuid is wrong).")
    categories = [c for c in as_list(g(payload, "listing", "categories")) if isinstance(c, dict)]
    section = refs.section_of(categories[-1].get("full_slug") if categories else "")
    if section not in SECTIONS_OF[family]:
        raise _wrong_section(value, section, family)
    profile, failed = None, False
    if (family == "cars" and config.DUBIZZLE_SELLER_PHONES and g(payload, "leads", "is_phone_number_available")):
        # The seller block the page loads when a visitor presses "Call": it
        # wants the id of the listing's deepest category.
        category_id = (g(payload, "leads", "chat", "listing_metadata", "categoryId")
                       or (categories[-1].get("legacy_id") if categories else None))
        if category_id:
            try:
                profile = fetch.fetch_listing_profile(category_id, uuid)
            except (DubizzleSignInOnly, DubizzleNotFound):
                profile = None
            except UpstreamError as e:
                print(f"dubizzle: seller block of {uuid} failed, the listing goes out without its phone: {e}")
                failed = True
    result = parse(payload, profile)
    return DontCache(result) if failed else result      # the phone is asked again next time


def _cars_details(id):
    return _listing_details(id, "cars", parsers.parse_car)


def cars_details(**data):
    return cached_call("dubizzle.cars_details", data, _cars_details, ttl.LISTING_CACHE)


def _classifieds_details(id):
    return _listing_details(id, "classifieds", parsers.parse_classified)


def classifieds_details(**data):
    return cached_call("dubizzle.classifieds_details", data, _classifieds_details, ttl.LISTING_CACHE)


def _jobs_details(id):
    return _listing_details(id, "jobs", parsers.parse_job)


def jobs_details(**data):
    return cached_call("dubizzle.jobs_details", data, _jobs_details, ttl.LISTING_CACHE)


# ---- properties/details ------------------------------------------------------------

def _properties_details(id):
    kind, value = id.split(":", 1)
    link = value if kind == "link" else _pick(id, "properties")["link"]
    try:
        payload = fetch.fetch_property(link)
    except DubizzleNotFound:
        raise DubizzleNotFound(f"dubizzle has no property {value} (it was removed, or the link is wrong).")
    return parsers.parse_property(payload)


def properties_details(**data):
    return cached_call("dubizzle.properties_details", data, _properties_details, ttl.PROPERTY_CACHE)


# ---- search/suggestions, locations/autocomplete ------------------------------------

def _search_suggestions(query, section):
    request = _request(refs.SUGGESTION_INDEXES[section], query=query, per_page=SUGGESTIONS)
    rows = parsers.rows_of(fetch.search_one(request, "suggestions"), parsers.parse_suggestion)
    return {"query": query, "section": section, "count": len(rows), "suggestions": rows}


def search_suggestions(**data):
    return cached_call("dubizzle.search_suggestions", data, _search_suggestions, ttl.SUGGESTIONS_CACHE)


def _locations_autocomplete(query, city):
    request = _request(refs.LOCATIONS_INDEX, [city and f'("city.id"={city})'], query, per_page=LOCATIONS)
    rows = parsers.rows_of(fetch.search_one(request, "locations"), parsers.parse_location)
    return {"query": query, "count": len(rows), "locations": rows}


def locations_autocomplete(**data):
    return cached_call("dubizzle.locations_autocomplete", data, _locations_autocomplete, ttl.LOCATIONS_CACHE)


# ---- agents ------------------------------------------------------------------------

def _agents_search(query, purpose, city, location_id, language, agency_id, page):
    # The index holds one record per agent, place and category, each with
    # the listing counts of that place: a search always names the category
    # (for sale also "any completion status") and ONE place, as the site's
    # agent directory does: the area or building, else the city, else the
    # whole UAE. A record of an area or a building carries no city.
    if location_id:
        place = f'("location_id"={location_id} OR "building_id"={location_id})'
    else:
        place = f'("city_id"={city or ALL_UAE})'
    filters = [
        _is("category_slug", refs.AGENT_PURPOSES[purpose]),
        purpose == "sale" and _is("completion_status", "all"),
        place,
        language and _is("languages.en", language),
        agency_id and f'("agency_id"={agency_id})',
    ]
    checks = []
    if location_id:
        checks.append(_place_check(location_id))
    if language:
        checks.append((refs.AGENTS_INDEX, _is("languages.en", language),
                       f"No agent on dubizzle lists the language '{language}'. Write it in English: Arabic, Russian, Hindi."))
    if agency_id:
        checks.append((refs.AGENCIES_INDEX, f"dbz_id={agency_id}", f"dubizzle has no agency with the id {agency_id}."))
    rows, pagination = _search(refs.AGENTS_INDEX, parsers.parse_agent_row, page, filters, query, checks, "agents search")
    return {"agents": rows, "pagination": pagination}


def agents_search(**data):
    return cached_call("dubizzle.agents_search", data, _agents_search, ttl.DIRECTORY_CACHE)


def _number_of(ref):
    """'191110' or 'lorana-properties-191110' -> 191110"""
    return int(ref.rsplit("-", 1)[-1])


def _agents_details(id):
    number = _number_of(id)
    own = f"(agent_profile.id={number})"
    record, total, checked, truchecked = fetch.search([
        _request(refs.AGENTS_INDEX, [f"id={number}"], per_page=1),
        _request(refs.ALL_INDEX, [own], per_page=1),
        _request(refs.ALL_INDEX, [own, '(verification_state:"checked")'], per_page=0),
        _request(refs.ALL_INDEX, [own, '(verification_state:"truchecked")'], per_page=0),
    ], "agent lookup")
    slug = id if not id.isdigit() else (g(record, "hits", 0, "slug") or g(total, "hits", 0, "agent_profile", "slug"))
    missing = DubizzleNotFound(f"dubizzle has no agent {id} (/dubizzle/agents/search lists agents with their ids).")
    if not slug:
        raise missing
    try:
        payload = fetch.fetch_agent(slug)
    except DubizzleNotFound:
        raise missing
    return parsers.parse_agent(payload, {"total": total.get("nbHits"), "checked": checked.get("nbHits"),
                                         "truchecked": truchecked.get("nbHits")})


def agents_details(**data):
    return cached_call("dubizzle.agents_details", data, _agents_details, ttl.PROFILE_CACHE)


def _agents_listings(id, page):
    number = _number_of(id)
    checks = [(refs.AGENTS_INDEX, f"id={number}",
               f"dubizzle has no agent {id} (/dubizzle/agents/search lists agents with their ids).")]
    rows, pagination = _search(refs.ALL_INDEX, parsers.parse_property_row, page, [f"(agent_profile.id={number})"],
                               None, checks, "agent listings")
    return {"agent_id": number, "properties": rows, "pagination": pagination}


def agents_listings(**data):
    return cached_call("dubizzle.agents_listings", data, _agents_listings, ttl.SEARCH_CACHE)


# ---- agencies ----------------------------------------------------------------------

def _agencies_search(query, page):
    rows, pagination = _search(refs.AGENCIES_INDEX, parsers.parse_agency_row, page, (), query, (), "agencies search")
    return {"agencies": rows, "pagination": pagination}


def agencies_search(**data):
    return cached_call("dubizzle.agencies_search", data, _agencies_search, ttl.DIRECTORY_CACHE)


def _agencies_details(id):
    number = _number_of(id)
    record, listings = fetch.search([
        _request(refs.AGENCIES_INDEX, [f"dbz_id={number}"], per_page=1),
        _request(refs.ALL_INDEX, [f"(agent.id={number})"], per_page=0),
    ], "agency lookup")
    row = g(record, "hits", 0) or {}
    slug = id if not id.isdigit() else row.get("slug")
    missing = DubizzleNotFound(f"dubizzle has no agency {id} (/dubizzle/agencies/search lists agencies with their ids).")
    if not slug:
        raise missing
    try:
        payload = fetch.fetch_agency(slug)
    except DubizzleNotFound:
        raise missing
    return parsers.parse_agency(payload, row, listings.get("nbHits"))


def agencies_details(**data):
    return cached_call("dubizzle.agencies_details", data, _agencies_details, ttl.PROFILE_CACHE)


def _agencies_listings(id, page):
    number = _number_of(id)
    checks = [(refs.AGENCIES_INDEX, f"dbz_id={number}",
               f"dubizzle has no agency {id} (/dubizzle/agencies/search lists agencies with their ids).")]
    rows, pagination = _search(refs.ALL_INDEX, parsers.parse_property_row, page, [f"(agent.id={number})"], None,
                               checks, "agency listings")
    return {"agency_id": number, "properties": rows, "pagination": pagination}


def agencies_listings(**data):
    return cached_call("dubizzle.agencies_listings", data, _agencies_listings, ttl.SEARCH_CACHE)


# ---- projects ----------------------------------------------------------------------

def _projects_search(query, city, developer, handover_year, bedrooms, sort, page):
    filters = [
        city and f'("city.id"={city})',
        developer and _is("developer.name.en", developer),
        handover_year and _eq("handover_year", handover_year),
        bedrooms is not None and _eq("bedrooms", bedrooms),
    ]
    checks = []
    if developer:
        checks.append((refs.PROJECT_SORTS["popular"], _is("developer.name.en", developer),
                       f"dubizzle lists no developer named '{developer}'. Write the name as the site shows it: Emaar."))
    rows, pagination = _search(refs.PROJECT_SORTS[sort], parsers.parse_project_row, page, filters, query, checks,
                               "projects search")
    return {"projects": rows, "pagination": pagination}


def projects_search(**data):
    return cached_call("dubizzle.projects_search", data, _projects_search, ttl.DIRECTORY_CACHE)


def _projects_details(id):
    slug = id
    missing = DubizzleNotFound(f"dubizzle has no new project {id} (/dubizzle/projects/search lists projects with their ids).")
    if id.isdigit():
        record = fetch.search_one(_request(refs.PROJECT_SORTS["popular"], [f"id={id}"], per_page=1), "project lookup")
        slug = str(g(record, "hits", 0, "slug") or "").strip("/")
        if not slug:
            raise missing
    try:
        payload = fetch.fetch_project(slug)
    except DubizzleNotFound:
        raise missing
    return parsers.parse_project(payload)


def projects_details(**data):
    return cached_call("dubizzle.projects_details", data, _projects_details, ttl.PROFILE_CACHE)


# ---- sellers, businesses -----------------------------------------------------------

def _sellers_details(id, page):
    try:
        payload = fetch.fetch_seller(id, page)
    except DubizzleNotFound:
        if page == 1:
            raise DubizzleNotFound(f"dubizzle has no public seller profile {id} (the seller hides it, or the id is wrong).")
        # a page past the seller's last: the profile with an empty page
        first = sellers_details(id=id, page=1)
        return {**{key: value for key, value in first.items() if key not in ("listings", "pagination")}, "listings": [],
                "pagination": {**first["pagination"], "page": page, "has_next": False}}
    seller = parsers.parse_seller(payload, id)
    total = seller["listings_count"]
    seller["pagination"] = {"page": page, "items_per_page": SELLER_LISTINGS, "has_next": bool(payload.get("next")),
                            "total_pages": -(-total // SELLER_LISTINGS) if total is not None else None,
                            "total_count": total}
    return seller


def sellers_details(**data):
    return cached_call("dubizzle.sellers_details", data, _sellers_details, ttl.SELLER_CACHE)


def _businesses_details(id):
    try:
        return parsers.parse_business(fetch.fetch_business(id))
    except DubizzleNotFound:
        raise DubizzleNotFound(f"dubizzle has no business profile {id}.")


def businesses_details(**data):
    return cached_call("dubizzle.businesses_details", data, _businesses_details, ttl.PROFILE_CACHE)


def _businesses_reviews(id, cursor):
    try:
        payload = fetch.fetch_business_reviews(id, cursor)
    except DubizzleBadRequest:
        raise DubizzleBadRequest("cursor is not one this business's reviews gave (use `next_cursor` of the page before).")
    except DubizzleNotFound:
        raise DubizzleNotFound(f"dubizzle has no business profile {id}.")
    reviews = parsers.parse_reviews(payload)
    if not reviews["reviews"] and not reviews["reviews_count"] and not cursor:
        businesses_details(id=id)       # a business nobody reviewed and one that does not exist answer alike: 404 the second
    return {"business_id": id, **reviews}


def businesses_reviews(**data):
    return cached_call("dubizzle.businesses_reviews", data, _businesses_reviews, ttl.REVIEWS_CACHE)
