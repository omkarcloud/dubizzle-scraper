"""JSON -> clean dicts for every /dubizzle/* endpoint. Pure functions, no I/O.

Two families of raw input (fixtures/ captured 2026-12-05):

  search rows    the hits of the site's Algolia indexes: listings (cars,
                 rental cars, classified ads, jobs, properties), agents,
                 agencies, projects, locations, suggestions
  detail answers the site's JSON API: a listing ({listing, lister, leads}),
                 a property, an agent, an agency, a project, a seller's
                 profile, a business and its reviews

Conventions: prices are whole AED amounts with a separate `currency`; a
timestamp the site gives in epoch seconds becomes ISO UTC; a label the site
writes in English and Arabic keeps the English text (`title_ar` beside the
title where the two differ); sizes are square feet, as the site shows them.
"""
import json
from urllib.parse import unquote

from scraper_utils.dates import epoch_utc, iso_utc
from scraper_utils.text import clean, html_to_text, multiline
from scraper_utils.values import as_dict, as_list, bool_or_none, g, number, to_int
from dubizzle import refs

CURRENCY = refs.CURRENCY

SELLER_TYPES = {"OW": "owner", "DL": "dealer", "DS": "dealership", "RL": "rental_company"}
ACCOUNT_TYPES = {"IN": "individual", "VB": "business"}
LISTED_BY = {"AG": "agent", "LA": "landlord", "DV": "developer"}
COMPLETION = {"completed": "ready", "off_plan": "off-plan"}
EMPLOYMENT_TYPES = {"FT": "full-time", "PT": "part-time", "CO": "contract", "TP": "temporary", "OT": "other"}

# detail slugs lifted out of a car's `details` list into its `specs`
CAR_SPECS = (
    ("body_type", "body_type"), ("fuel_type", "fuel_type"), ("transmission", "transmission_type"),
    ("regional_specs", "regional_specs"), ("exterior_color", "exterior_color"),
    ("interior_color", "interior_color"), ("doors", "doors"), ("cylinders", "no_of_cylinders"),
    ("horsepower", "horsepower"), ("engine_capacity", "engine_capacity_cc"),
    ("seating_capacity", "seating_capacity"), ("steering_side", "steering_side"), ("drive_type", "drive_type"),
    ("warranty", "warranty"), ("target_market", "target_market"),
)
CAR_FEATURES = ("exterior_features", "comfort_and_convenience", "driver_assistance_and_safety",
                "entertainment_and_technology")
# detail slugs that only repeat a field the row already has
REPEATED_SLUGS = {"price", "make", "model", "motors_trim", "year", "kilometers", "seller_type", "agent",
                  "make_model_trim", "skills", "rental_details"}
JOB_FIELDS = (
    ("role", "job_title"), ("company_name", "company_name"), ("company_size", "company_size"),
    ("industry", "industry"), ("employment_type", "required_commitment"),
    ("experience", "required_work_experience"), ("education", "required_education_level"),
    ("monthly_salary", "salary"), ("gender", "gender"), ("benefits", "benefits"), ("skills", "skill"),
)


# ---- small helpers -------------------------------------------------------------------

NOTHING_WORDS = {"n/a", "na", "-", "--", "null", "undefined"}        # what the site writes where it has no value


def text(value):
    """clean(), with the site's words for "no value" (N/A, -) as None."""
    out = clean(value)
    return None if out is None or out.lower() in NOTHING_WORDS else out


def en(value):
    """The English text of a {en, ar} label; a plain value as it is."""
    if isinstance(value, dict):
        value = value.get("en")
    return text(value) if isinstance(value, str) else value


def ar(value, english=None):
    """The Arabic text of a {en, ar} label when it differs from the English one, else None."""
    arabic = text(value.get("ar")) if isinstance(value, dict) and isinstance(value.get("ar"), str) else None
    return arabic if arabic and arabic != english else None


def money(value):
    """A price as a number (whole amounts as int); None for nothing and for 0 (the site's "no price")."""
    amount = number(value)
    return amount if amount else None


def flag(value):
    """True / False, also for the site's "Yes" / "No" / "true" texts; None for anything else."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("yes", "true", "no", "false"):
        return value.strip().lower() in ("yes", "true")
    return None


def when(value):
    """Epoch seconds (a number or digits) -> ISO UTC; an ISO text -> ISO UTC; else None."""
    if isinstance(value, str) and not value.strip().isdigit():
        return iso_utc(value) if value.strip() else None
    return epoch_utc(to_int(value))


def plain(value):
    """A description as plain text: the site keeps some with <br> tags and entities."""
    if not isinstance(value, str) or not value.strip():
        return None
    return (html_to_text(value) if "<" in value or "&" in value else multiline(value)) or None


def _dedupe(values):
    out = []
    for value in values:
        if value not in (None, "") and value not in out:
            out.append(value)
    return out


def _value(value):
    """A detail's value as the caller reads it: text cleaned, a list of texts, a bool or a number as it is."""
    if isinstance(value, dict):
        value = value.get("en", value.get("value"))
    if isinstance(value, str):
        out = text(value)
        if out and out[0] == "[" and out[-1] == "]":          # a list the site kept as JSON text
            try:
                return _value(json.loads(out))
            except ValueError:
                pass
        return out
    if isinstance(value, list):
        return _dedupe(_value(v) for v in value) or None
    return value


def details_of_row(raw):
    """A search row's `details` map ({label: {en: {label, value}, slug, ordering}}) -> [{name, slug, value}]
    in the site's order."""
    rows = []
    for label, item in as_dict(raw).items():
        item = as_dict(item)
        value = _value(g(item, "en", "value"))
        if value in (None, "", []):
            continue
        rows.append((to_int(item.get("ordering")) or 0, {
            "name": clean(g(item, "en", "label")) or clean(label), "slug": item.get("slug"), "value": value}))
    return [row for _, row in sorted(rows, key=lambda pair: pair[0])]


def details_of_listing(raw):
    """A detail answer's `details` groups ({primary: [{label, value, slug}], secondary: [...]}) -> [{name, slug, value}]."""
    rows = []
    for group in ("make_model_trim", "primary", "secondary", "requirements", "rental_details"):
        for item in as_list(as_dict(raw).get(group)):
            value = _value(as_dict(item).get("value"))
            if value in (None, "", []):
                continue
            rows.append({"name": clean(item.get("label")), "slug": item.get("slug"), "value": value})
    return rows


def _by_slug(details):
    return {row["slug"]: row["value"] for row in details if row.get("slug")}


def _as_list(value):
    """A feature list: a list as it is, the site's comma-joined text split."""
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return _dedupe(part.strip() for part in value.split(","))
    return []


def _rest(details, lifted):
    return [row for row in details if row.get("slug") not in lifted and row.get("slug") not in REPEATED_SLUGS]


def _photos(hit):
    photos = hit.get("photo_mains")
    if not photos and isinstance(hit.get("photos"), list):
        photos = [g(p, "main") if isinstance(p, dict) else p for p in hit["photos"]]
    if not photos:
        single = hit.get("photo")
        photos = [g(single, "main") if isinstance(single, dict) else single]
    return _dedupe(photos)


def _category(hit):
    """{id, name, path, names} of a row's category. The index lists a category's
    path once per level, widest first or deepest first: the deepest is the
    row's own, and `names` runs from the widest to it."""
    block = as_dict(hit.get("category_v2") or hit.get("categories_v2") or hit.get("categories"))
    paths = [p for p in as_list(block.get("slug_paths")) if isinstance(p, str)]
    names = as_list(block.get("names_en")) or as_list(g(block, "name", "en"))
    ids = as_list(block.get("ids"))
    order = sorted(range(len(paths)), key=lambda i: paths[i].count("/"))
    named = [clean(names[i]) for i in order if i < len(names)] if len(names) == len(paths) else [clean(n) for n in names]
    deepest = order[-1] if order else None
    return {
        "id": to_int(hit.get("category_id")) or (to_int(ids[deepest]) if deepest is not None and deepest < len(ids) else None),
        "name": named[-1] if named else None,
        "path": paths[deepest] if deepest is not None else None,
        "names": named,
    }


def category_path(hit):
    """The deepest category path of a row ('motors/used-cars/toyota/prado'), or ''."""
    return _category(hit)["path"] or ""


def _place_names(hit):
    """A row's location from the widest place to the narrowest (['UAE', 'Dubai', 'Al Garhoud', 'Ithraa Tower'])."""
    path = g(hit, "location_path", "en")
    if isinstance(path, dict) and path:
        last = path[sorted(path)[-1]]
        return [part.strip() for part in str(last).split(">")]
    return _dedupe(clean(n) for n in as_list(g(hit, "location_list", "en")) or as_list(g(hit, "places", "en")))


def _coordinates(point):
    """(latitude, longitude) of a {lat, lng} point. The search index stores
    properties with the two swapped (a latitude of 55): the UAE lies at
    22-27 N, 51-57 E, so a "latitude" above 40 is the longitude."""
    lat, lng = number(g(point, "lat")), number(g(point, "lng"))
    if lat is None or lng is None:
        return None, None
    if abs(lat) > 40 >= abs(lng):
        lat, lng = lng, lat
    return lat, lng


def pagination_of(result, page, per_page):
    """The pagination block of one search answer. `total_count` is every
    match; `total_pages` is the pages the site's search serves (it stops at a
    depth of its own: 10,000 cars, 80,000 properties, 1,000 jobs ...)."""
    total = to_int(result.get("nbHits")) or 0
    pages = to_int(result.get("nbPages"))
    if pages is None:
        pages = -(-total // per_page) if per_page else 0
    return {"page": page, "items_per_page": per_page, "total_pages": pages, "total_count": total}


def rows_of(result, parse):
    """The parsed rows of one search answer."""
    return [parse(hit) for hit in as_list(result.get("hits")) if isinstance(hit, dict)]


# ---- listing rows (cars, rental cars, classified ads, jobs, any) -----------------------

def _seller_of_row(hit):
    return {
        "id": g(hit, "user", "id") or g(hit, "business", "owner_id"),
        "number": to_int(g(hit, "user", "legacy_id")) or to_int(hit.get("user_id")),
        "type": SELLER_TYPES.get(hit.get("seller_type")) or ACCOUNT_TYPES.get(hit.get("seller_account_type")),
        "dealer_id": to_int(hit.get("auto_agent_id")),
        "logo": hit.get("agent_logo") or hit.get("trusted_seller_logo") or hit.get("jobs_logo") or None,
        "business_id": g(hit, "business", "id"),
        "business_name": clean(g(hit, "business", "name")),
        "is_verified_user": bool_or_none(hit.get("is_verified_user")),
        "is_verified_business": bool_or_none(hit.get("is_verified_business")),
    }


def _row_base(hit):
    title = en(hit.get("name"))
    names = _place_names(hit)
    return {
        "id": to_int(hit.get("id")),
        "uuid": hit.get("uuid"),
        "title": title,
        "title_ar": ar(hit.get("name"), title),
        "link": en(hit.get("absolute_url")),
        "short_link": hit.get("permalink") or hit.get("short_url") or None,
        "price": money(hit.get("price")),
        "currency": CURRENCY,
        "category": _category(hit),
        "location": {
            "city": en(hit.get("site")) if not isinstance(g(hit, "site", "name"), dict) else en(g(hit, "site", "name")),
            "neighbourhood": en(hit.get("neighbourhood")),
            "path": names,
            "location_ids": _dedupe(to_int(i) for i in as_list(g(hit, "places", "id"))),
            "latitude": _coordinates(hit.get("_geoloc"))[0],
            "longitude": _coordinates(hit.get("_geoloc"))[1],
        },
    }


def _row_tail(hit):
    return {
        "photos": _photos(hit),
        "photos_count": to_int(hit.get("photos_count")),
        "video_link": hit.get("video_url") or None,
        "seller": _seller_of_row(hit),
        "has_phone_number": bool_or_none(hit.get("has_phone_number")),
        "has_whatsapp_number": bool_or_none(hit.get("has_whatsapp_number")),
        "can_chat": bool_or_none(hit.get("can_chat")),
        "is_premium": bool_or_none(hit.get("is_premium")),
        "is_featured": bool_or_none(hit.get("is_super_ad")),
        "is_promoted": bool_or_none(hit.get("promoted")) if "promoted" in hit else bool_or_none(hit.get("highlighted_ad")),
        "language": hit.get("language") or None,
        "posted_at": when(hit.get("added")),
        "created_at": when(hit.get("created_at")),
        "updated_at": when(hit.get("last_updated_at")),
    }


def _car_block(by_slug, hit=None):
    hit = hit or {}
    names = as_list(g(hit, "category_v2", "names_en"))
    specs = {key: by_slug.get(slug) for key, slug in CAR_SPECS}
    return {
        "make": by_slug.get("make") or (clean(names[2]) if len(names) > 2 else None),
        "model": by_slug.get("model") or (clean(names[3]) if len(names) > 3 else None),
        "trim": clean(g(hit, "motors_trim", "name")) or by_slug.get("motors_trim"),
        "year": to_int(hit.get("year")) or to_int(by_slug.get("year")),
        "kilometers": to_int(hit.get("kilometers")) if hit.get("kilometers") is not None else to_int(by_slug.get("kilometers")),
        "specs": specs,
        "features": {key: _as_list(by_slug.get(key)) for key in CAR_FEATURES},
    }


def parse_car_row(hit):
    """One used car (or another motors listing) of a search answer."""
    details = details_of_row(hit.get("details"))
    by_slug = _by_slug(details)
    lifted = {slug for _, slug in CAR_SPECS} | set(CAR_FEATURES)
    row = _row_base(hit)
    row.update(_car_block(by_slug, hit))
    row.update({
        "condition": hit.get("car_condition") or None,
        "is_inspected": bool_or_none(hit.get("is_inspected_by_dubizzle")),
        "is_export_only": bool_or_none(hit.get("is_export_car")),
        "is_reserved": bool_or_none(hit.get("is_reserved")),
        "is_coming_soon": bool_or_none(hit.get("is_coming_soon")),
        "has_360_view": bool_or_none(hit.get("has_view360")),
        "details": _rest(details, lifted),
    })
    row.update(_row_tail(hit))
    return row


def parse_rental_row(hit):
    """One rental car of a search answer."""
    details = details_of_row(hit.get("details"))
    by_slug = _by_slug(details)
    lifted = {slug for _, slug in CAR_SPECS} | set(CAR_FEATURES)
    row = _row_base(hit)
    row.pop("price")
    row.update({
        "daily_price": money(hit.get("daily_rental_price")),
        "weekly_price": money(hit.get("weekly_rental_price")),
        "monthly_price": money(hit.get("monthly_rental_price")),
    })
    row.update(_car_block(by_slug, hit))
    row.update({
        "rental_periods": [v.get("value") for v in as_list(hit.get("rental_type")) if isinstance(v, dict)],
        "rental_options": as_list(hit.get("rental_options")),
        "has_360_view": bool_or_none(hit.get("has_view360")),
        "details": _rest(details, lifted),
    })
    row.update(_row_tail(hit))
    return row


def parse_classified_row(hit):
    """One classified ad of a search answer."""
    details = details_of_row(hit.get("details"))
    row = _row_base(hit)
    row.update({
        "pre_discount_price": money(hit.get("pre_discount_price")),
        "discount_percentage": number(hit.get("discount_percentage")) or None,
        "details": _rest(details, ()),
        "is_trusted_seller": bool_or_none(hit.get("is_trusted_seller")),
    })
    row.update(_row_tail(hit))
    return row


def _job_block(by_slug):
    block = {key: by_slug.get(slug) for key, slug in JOB_FIELDS}
    block["is_remote"] = flag(by_slug.get("remote_job"))
    block["is_cv_required"] = flag(by_slug.get("required_cv"))
    for key in ("benefits", "skills"):
        block[key] = _as_list(block[key])
    return block


def parse_job_row(hit):
    """One job of a search answer."""
    details = details_of_row(hit.get("details"))
    by_slug = _by_slug(details)
    lifted = {slug for _, slug in JOB_FIELDS} | {"remote_job", "required_cv", "work_experience", "hide_company_name"}
    row = _row_base(hit)
    row.pop("price"), row.pop("currency")
    row.update(_job_block(by_slug))
    row["details"] = _rest(details, lifted)
    row.update(_row_tail(hit))
    return row


def is_property_hit(hit):
    return "categories_v2" in hit or "listed_by" in hit or category_path(hit).startswith("property-")


def kind_of(hit):
    """What a row of the all-site index is: car, rental-car, property, job or classified
    (the name of the endpoint family that serves its details)."""
    if is_property_hit(hit):
        return "property"
    path = category_path(hit)
    if path.startswith("motors/rental-cars"):
        return "rental-car"
    if path.startswith("motors/used-cars"):
        return "car"
    if path.startswith("jobs"):
        return "job"
    return path.split("/", 1)[0] or None


def parse_listing_row(hit):
    """One row of the all-site search: the fields every kind of listing has,
    plus `kind`. A property row is cut from the property parser so its price,
    place and seller read like any other row's."""
    if is_property_hit(hit):
        full = parse_property_row(hit)
        base = {key: full.get(key) for key in ("id", "uuid", "title", "title_ar", "link", "short_link", "price",
                                               "currency", "category")}
        base["location"] = {key: full["location"].get(key) for key in ("city", "neighbourhood", "path", "location_ids",
                                                                       "latitude", "longitude")}
        details = [{"name": name, "slug": slug, "value": full.get(slug)} for name, slug in
                   (("Bedrooms", "bedrooms"), ("Bathrooms", "bathrooms"), ("Size (sq ft)", "size_sqft"),
                    ("Furnished", "is_furnished"), ("Listed by", "listed_by")) if full.get(slug) is not None]
        tail = _row_tail(hit)
        tail["seller"].update({"type": full.get("listed_by"), "business_name": g(full, "agency", "name")})
        kind = "property"
    else:
        base, kind, tail = _row_base(hit), kind_of(hit), _row_tail(hit)
        details = _rest(details_of_row(hit.get("details")), ())
    row = dict(base)
    row["kind"] = kind
    row["details"] = details
    row.update(tail)
    return row


# ---- property rows ---------------------------------------------------------------------

def _agent_of_row(hit):
    agent = as_dict(hit.get("agent_profile"))
    if not agent:
        return None
    name = en(agent.get("name"))
    return {"id": to_int(agent.get("id")), "slug": agent.get("slug"), "name": name,
            "link": f"{refs.SITE}/property-agents/{agent['slug']}/" if agent.get("slug") else None,
            "photo": agent.get("profile_pic") or None,
            "is_emirati": bool_or_none(agent.get("is_emirati_agent"))}


def _agency_of_row(hit):
    agency = as_dict(hit.get("agent"))
    if not agency:
        return None
    return {"id": to_int(agency.get("id")), "slug": agency.get("slug"), "name": en(agency.get("name")),
            "link": f"{refs.SITE}/property-agencies/{agency['slug']}/" if agency.get("slug") else None,
            "logo": agency.get("logo") or None}


def _property_category(block):
    paths = [p for p in as_list(as_dict(block).get("slug_paths")) if isinstance(p, str)]
    return max(paths, key=lambda p: p.count("/")) if paths else None


def parse_property_row(hit):
    """One property of a search answer."""
    title = en(hit.get("name"))
    path = _property_category(hit.get("categories_v2") or hit.get("categories") or hit.get("category_v2"))
    segments = (path or "").split("/")
    lat, lng = _coordinates(hit.get("_geoloc"))
    description = plain(g(hit, "description", "en")) if isinstance(hit.get("description"), dict) else None
    row = {
        "id": to_int(hit.get("id")),
        "uuid": hit.get("uuid"),
        "title": title,
        "title_ar": ar(hit.get("name"), title),
        "link": en(hit.get("absolute_url")),
        "short_link": hit.get("short_url") or hit.get("permalink") or None,
        "reference": clean(hit.get("property_reference")),
        "external_id": to_int(hit.get("external_id")),
        "purpose": {"property-for-rent": "rent", "property-for-sale": "sale"}.get(segments[0]),
        "property_type": segments[2] if len(segments) > 2 else None,
        "category": _category(hit),
        "price": None if hit.get("is_price_hidden") else money(hit.get("price")),
        "currency": CURRENCY,
        "rent_period": en(g(hit, "rent_is_paid", "name")) or en(hit.get("payment_frequency")),
        "bedrooms": to_int(hit.get("bedrooms")),
        "bathrooms": to_int(hit.get("bathrooms")),
        "size_sqft": number(hit.get("size")) or None,
        "plot_area_sqft": number(hit.get("plot_area")) or None,
        "is_furnished": bool_or_none(hit.get("furnished")),
        "completion_status": COMPLETION.get(hit.get("completion_status")),
        "description": description,
        "amenities": _dedupe(en(a) for a in as_list(hit.get("amenities_v2"))),
        "details": [row for row in _labelled(hit.get("property_info")) if row["slug"] != "purpose"],
        "location": {
            "city": en(g(hit, "city", "name")) or en(g(hit, "site", "name")),
            "neighbourhood": en(hit.get("neighbourhood")) or text(g(hit, "neighborhoods", "name", "en", 0)),
            "building": en(g(hit, "building", "name")) if isinstance(hit.get("building"), dict) else None,
            "path": _place_names(hit),
            "location_ids": as_list(g(hit, "neighborhoods", "ids")),
            "latitude": lat,
            "longitude": lng,
        },
        "listed_by": LISTED_BY.get(g(hit, "listed_by", "value")),
        "agent": _agent_of_row(hit),
        "agency": _agency_of_row(hit),
        "is_verified": bool_or_none(hit.get("is_verified")),
        "verification_state": hit.get("verification_state") or None,
        "verified_at": when(hit.get("trucheck_verified_at")),
        "is_developer_listing": bool_or_none(hit.get("is_developer_listing")),
        "project_link": hit.get("project_url") or None,
        "price_drop": hit.get("price_drop") or None,
        "photos": _photos(hit),
        "photos_count": to_int(hit.get("photos_count")),
        "video_link": hit.get("video_url") or None,
        "tour_link": hit.get("tour_url") or hit.get("tour_360") or None,
        "has_sms_number": bool_or_none(hit.get("has_sms_number")),
        "has_whatsapp_number": bool_or_none(hit.get("has_whatsapp_number")),
        "has_email": bool_or_none(hit.get("has_email")),
        "is_premium": bool_or_none(hit.get("is_premium")),
        "is_featured": bool_or_none(hit.get("featured_listing")),
        "posted_at": when(hit.get("added")),        # a property row carries no other date
    }
    return row


# ---- listing details (the JSON API) ------------------------------------------------------

def _seller_of_listing(lister, leads, profile):
    lister, leads, profile = as_dict(lister), as_dict(leads), as_dict(profile)
    business = as_dict(lister.get("business"))
    hidden = leads.get("hide_public_profile")
    return {
        "id": lister.get("id"),
        "number": to_int(lister.get("legacy_id")),
        "name": clean(lister.get("name")) or clean(profile.get("full_name")),
        "link": f"{refs.SITE}/public-profile/{lister['id']}/" if lister.get("id") and hidden is False else None,
        "photo": lister.get("photo_url") or None,
        "phone": clean(profile.get("phone_number")),
        "is_dealer": bool_or_none(lister.get("is_agent")),
        "dealer_id": to_int(lister.get("auto_agent_id")),
        "business_id": business.get("id"),
        "business_name": clean(business.get("name")),
        "active_listings": to_int(lister.get("active_listings_count")),
        "rating": number(g(leads, "user_rating", "rating")) or None,
        "reviews_count": to_int(g(leads, "user_rating", "reviews_count")),
        "is_verified_user": bool_or_none(lister.get("is_verified_user")),
        "is_verified_business": bool_or_none(lister.get("is_verified_business")),
        "is_phone_verified": bool_or_none(lister.get("is_phone_number_verified")),
        "is_email_verified": bool_or_none(lister.get("is_email_verified")),
        "has_phone_number": bool_or_none(leads.get("is_phone_number_available")),
        "has_whatsapp": bool_or_none(lister.get("is_whatsapp_enabled")),
        "joined_at": when(lister.get("joined_timestamp")),
    }


def _listing_base(payload, profile=None):
    listing = as_dict(payload.get("listing"))
    categories = [c for c in as_list(listing.get("categories")) if isinstance(c, dict)]
    last = categories[-1] if categories else {}
    lat, lng = _coordinates(g(listing, "location", "coordinates"))
    place = clean(g(listing, "location", "name"))
    return {
        "id": to_int(listing.get("listing_id")),
        "uuid": listing.get("uuid"),
        "title": clean(listing.get("name")),
        "link": listing.get("absolute_url") or None,
        "short_link": listing.get("short_url") or None,
        "price": money(g(listing, "price", "raw")),
        "currency": g(listing, "price", "currency") or CURRENCY,
        "pre_discount_price": money(listing.get("pre_discount_price")),
        "discount_percentage": number(listing.get("discount_percentage")) or None,
        "description": plain(listing.get("description")),
        "category": {
            "id": to_int(last.get("legacy_id")),
            "name": en(last.get("name")),
            "path": last.get("full_slug") or None,
            "names": [en(c.get("name")) for c in categories],
        },
        "location": {
            "name": place,
            "path": list(reversed([part.strip() for part in place.split(",")])) if place else [],
            # the answer lists them narrowest first; like `path`, they go out widest first
            "location_ids": list(reversed(_dedupe(to_int(i) for i in as_list(g(listing, "location", "id"))))),
            "latitude": lat,
            "longitude": lng,
        },
    }


def _listing_tail(payload, profile=None):
    listing = as_dict(payload.get("listing"))
    return {
        "photos": _dedupe(as_list(listing.get("photos"))),
        "photos_count": len(as_list(listing.get("photos"))),
        "has_video": bool_or_none(listing.get("has_video_url")),
        "seller": _seller_of_listing(payload.get("lister"), payload.get("leads"), profile),
        "is_promoted": bool_or_none(listing.get("is_promoted")),
        "is_featured": bool_or_none(listing.get("is_featured")),
        "is_reserved": bool_or_none(listing.get("is_reserved")),
        "can_chat": bool_or_none(listing.get("is_chat_enabled")),
        "posted_at": when(listing.get("posted_timestamp")),
        "expires_at": when(listing.get("expired_timestamp")),
    }


def parse_car(payload, profile=None):
    """A car (or another motors listing, a rental car included) in full.
    `profile` is the seller block that carries the phone number, when it was asked for."""
    listing = as_dict(payload.get("listing"))
    details = details_of_listing(listing.get("details"))
    by_slug = _by_slug(details)
    lifted = {slug for _, slug in CAR_SPECS} | set(CAR_FEATURES)
    names = [en(c.get("name")) for c in as_list(listing.get("categories")) if isinstance(c, dict)]
    row = _listing_base(payload)
    car = _car_block(by_slug)
    car["make"] = car["make"] or (names[2] if len(names) > 2 else None)
    car["model"] = car["model"] or (names[3] if len(names) > 3 else None)
    row.update(car)
    report = as_dict(listing.get("car_report"))
    row.update({
        "vin": clean(g(report, "params", "vin")),
        "has_history_report": bool_or_none(report.get("has_report")),
        "is_inspected": bool_or_none(listing.get("is_inspected_by_dubizzle")),
        "inspection_status": listing.get("inspection_status") or None,
        "inspection_date": when(listing.get("inspection_date")),
        "is_export_only": bool_or_none(listing.get("is_export_car")),
        "is_coming_soon": bool_or_none(listing.get("is_coming_soon")),
        "details": _rest(details, lifted),
    })
    row.update(_listing_tail(payload, profile))
    return row


def _variation(option):
    """One attribute a classified ad is sold in (Model, Storage ...) and the
    listings that are its other values."""
    attribute = as_dict(option.get("attribute"))
    options = []
    for item in as_list(option.get("options")):
        variant, tag = as_dict(g(item, "variant")), as_dict(g(item, "tag"))
        options.append({
            "value": clean(tag.get("name_en")) or clean(tag.get("name")),
            "slug": tag.get("slug") or None,
            "listing_id": to_int(variant.get("listing_id")),
            "listing_uuid": variant.get("listing_uuid") or None,
            "title": clean(variant.get("name")),
            "link": variant.get("absolute_url") or None,
            "price": money(g(variant, "price", "raw")),
            "photo": variant.get("photo_url") or None,
            "stock_level": variant.get("stock_level") or None,
        })
    return {"name": clean(attribute.get("name_en")) or clean(attribute.get("name")), "slug": attribute.get("slug") or None,
            "options": options}


def parse_classified(payload, profile=None):
    """A classified ad in full."""
    listing = as_dict(payload.get("listing"))
    row = _listing_base(payload)
    row.update({
        "details": _rest(details_of_listing(listing.get("details")), ()),
        "variations": [_variation(option) for option in as_list(payload.get("variation_options"))
                       if isinstance(option, dict)],
        "stock_level": listing.get("stock_level") or None,
        "return_policy_days": to_int(g(listing, "return_policy", "days")),
        "estimated_delivery_at": when(listing.get("estimated_delivery_date")),
    })
    row.update(_listing_tail(payload, profile))
    return row


def parse_job(payload, profile=None):
    """A job in full."""
    listing = as_dict(payload.get("listing"))
    details = details_of_listing(listing.get("details"))
    by_slug = _by_slug(details)
    lifted = {slug for _, slug in JOB_FIELDS} | {"remote_job", "required_cv", "work_experience", "hide_company_name"}
    row = _listing_base(payload)
    for key in ("price", "currency", "pre_discount_price", "discount_percentage"):
        row.pop(key)
    block = _job_block(by_slug)
    company = as_dict(listing.get("company"))
    block["role"] = block["role"] or clean(listing.get("job_role"))
    block["company_name"] = block["company_name"] or clean(company.get("name"))
    if listing.get("is_remote_job") is not None and block["is_remote"] is None:
        block["is_remote"] = bool_or_none(listing.get("is_remote_job"))
    row.update(block)
    row.update({
        "company_logo": company.get("logo") or None,
        "company_website": company.get("url") or None,
        "is_company_confidential": bool_or_none(company.get("is_confidential")),
        "details": _rest(details, lifted),
    })
    row.update(_listing_tail(payload, profile))
    return row


# ---- property details ------------------------------------------------------------------

def _labelled(items):
    """[{id, label, value}] -> [{name, slug, value}] (a property's info, summary and permit rows)."""
    rows = []
    for item in as_list(items):
        if not isinstance(item, dict):
            continue
        value = _value(item.get("value"))
        if value in (None, "", []):
            continue
        if item.get("id") in ("updated_at", "posted_on") and str(value).isdigit():
            value = when(value)
        rows.append({"name": en(item.get("label")), "slug": item.get("id"), "value": value})
    return rows


def _agent_of_property(payload):
    agent = as_dict(payload.get("agent_profile"))
    if not agent and not payload.get("agent_name"):
        return None
    name = en(agent.get("name")) or clean(payload.get("agent_name"))
    return {
        "id": to_int(agent.get("id")),
        "slug": agent.get("slug") or None,
        "name": name,
        "link": agent.get("agent_profile_url") or None,
        "photo": agent.get("profile_pic") or None,
        "phone": clean(agent.get("mobile_number")) or clean(agent.get("phone_number")),
        "whatsapp": clean(agent.get("whatsapp_number")),
        "email": clean(agent.get("email")),
        "broker_number": clean(agent.get("brn")),
        "experience_years": to_int(agent.get("experience")),
        "languages": _dedupe(en(l) for l in as_list(agent.get("languages"))),
        "specialities": _dedupe(en(s) for s in as_list(agent.get("specialities"))),
        "service_areas": _dedupe(en(a) for a in as_list(agent.get("service_areas"))),
        "bio": plain(en(agent.get("bio"))),
        "is_emirati": bool_or_none(agent.get("is_emirati_agent")),
    }


def _agency_of_property(payload):
    agency = as_dict(payload.get("agency"))
    profile = as_dict(payload.get("agent_profile"))
    if not agency:
        return None
    slug = profile.get("agency_slug") or agency.get("slug")
    return {
        "id": to_int(agency.get("dbz_id")),
        "slug": slug or None,
        "name": en(agency.get("name")),
        "link": f"{refs.SITE}/property-agencies/{slug}/" if slug else None,
        "logo": agency.get("logo") or None,
        "email": clean(agency.get("email")),
        "address": en(agency.get("address")),
        "ded_licence_number": clean(agency.get("ded_licence_no")),
        "adm_licence_number": clean(agency.get("adm_licence_no")),
        "rera_registration_number": clean(agency.get("rera_registration_number")),
    }


def _project_of_property(payload):
    info = as_dict(payload.get("new_project_info"))
    if not info:
        return None
    return {"name": en(info.get("name")), "link": en(info.get("absolute_url")),
            "developer": en(g(info, "developer", "name")), "handover": clean(info.get("handover_date")),
            "completion_percentage": number(info.get("completion_percentage")),
            "status": en(info.get("project_status"))}


def parse_property(payload):
    """A property in full (the JSON API's listing answer)."""
    title = en(payload.get("name"))
    section = payload.get("section_slug") or ""
    categories = [c for c in as_list(payload.get("categories")) if isinstance(c, dict)]
    if categories and categories[-1].get("slug") == section:      # the site lists them deepest first
        categories.reverse()
    last = categories[-1] if categories else {}
    lat, lng = _coordinates(payload.get("coordinates"))
    places = [en(p.get("name")) for p in as_list(payload.get("location_path")) if isinstance(p, dict)]
    info = _labelled(payload.get("property_info"))
    by_slug = _by_slug(info)
    furnished = by_slug.get("furnished")
    return {
        "id": to_int(payload.get("listing_id")),
        "uuid": payload.get("uuid"),
        "title": title,
        "title_ar": ar(payload.get("name"), title),
        "link": en(payload.get("absolute_url")),
        "short_link": payload.get("short_url") or payload.get("short_url_v2") or None,
        "reference": clean(payload.get("property_reference")),
        "external_id": to_int(payload.get("external_id")),
        "purpose": {"property-for-rent": "rent", "property-for-sale": "sale"}.get(section),
        "property_type": (last.get("slug") or None) if len(categories) > 2 else None,
        "category": {"id": to_int(payload.get("category_id")), "name": en(last.get("name")),
                     "path": "/".join([c.get("slug") for c in categories if c.get("slug")]) or None,
                     "names": [en(c.get("name")) for c in categories]},
        "price": None if payload.get("is_price_hidden") else money(payload.get("price")),
        "currency": CURRENCY,
        "rent_period": en(g(payload, "rent_is_paid", "name")) or en(payload.get("payment_frequency")),
        "bedrooms": to_int(payload.get("bedrooms")),
        "bathrooms": to_int(payload.get("bathrooms")),
        "size_sqft": number(payload.get("size")) or None,
        "plot_area_sqft": number(payload.get("plot_area")) or None,
        "is_furnished": (furnished == "Furnished") if furnished in ("Furnished", "Unfurnished") else None,
        "completion_status": COMPLETION.get(payload.get("completion_status")),
        "description": plain(en(payload.get("description")) if isinstance(payload.get("description"), dict)
                             else payload.get("description")),
        "amenities": _dedupe(en(a.get("name")) for a in as_list(payload.get("amenities")) if isinstance(a, dict)),
        "details": [row for row in info if row["slug"] not in ("purpose",)],
        "permits": _labelled(payload.get("rera_details")),
        "location": {
            "city": places[1] if len(places) > 1 else None,
            "neighbourhood": places[2] if len(places) > 2 else None,
            "building": en(g(payload, "building", "name")) if isinstance(payload.get("building"), dict) else (
                places[-1] if len(places) > 3 else None),
            "path": places,
            "location_ids": [to_int(p.get("id")) for p in as_list(payload.get("location_path")) if isinstance(p, dict)],
            "latitude": lat,
            "longitude": lng,
        },
        "listed_by": LISTED_BY.get(g(payload, "listed_by", "id")),
        "phone": clean(payload.get("phone_number")),
        "has_whatsapp_number": bool_or_none(payload.get("has_whatsapp_number")),
        "email": clean(payload.get("email")),
        "agent": _agent_of_property(payload),
        "agency": _agency_of_property(payload),
        "project": _project_of_property(payload),
        "is_verified": bool_or_none(payload.get("is_verified")),
        "verification_state": payload.get("verification_state") or None,
        "verified_at": when(payload.get("verified_at")),
        "availability": None if payload.get("property_availability_status") in (None, "", "Unknown")
        else clean(payload.get("property_availability_status")),
        "price_drop": payload.get("price_drop") or None,
        "photos": _dedupe(g(p, "main") for p in as_list(payload.get("photos"))),
        "photos_count": len(as_list(payload.get("photos"))),
        "video_link": payload.get("video_url") or None,
        "tour_link": payload.get("tour_url") or None,
        "is_premium": bool_or_none(payload.get("is_premium_ad")),
        "posted_at": when(payload.get("posted_on")),
    }


# ---- agents, agencies ---------------------------------------------------------------------

def parse_agent_row(hit):
    """One agent of the agent search (the index holds one record per agent, city and category)."""
    name = en(hit.get("name"))
    return {
        "id": to_int(hit.get("id")),
        "slug": hit.get("slug"),
        "name": name,
        "name_ar": ar(hit.get("name"), name),
        "link": f"{refs.SITE}/property-agents/{hit['slug']}/" if hit.get("slug") else None,
        "photo": hit.get("image_url") or None,
        "languages": _dedupe(en(l) for l in as_list(hit.get("languages"))),
        "listings_count": to_int(hit.get("listing_count")),
        "verified_listings_count": to_int(hit.get("verified_listing_count")),
        "response_rate": number(hit.get("response_rate")) or None,
        "agency": {
            "id": to_int(hit.get("agency_id")),
            "slug": hit.get("agency_slug") or None,
            "name": en(hit.get("agency_name")),
            "link": f"{refs.SITE}/property-agencies/{hit['agency_slug']}/" if hit.get("agency_slug") else None,
        },
        "has_whatsapp_number": bool_or_none(hit.get("has_whatsapp_number")),
        "has_sms_number": bool_or_none(hit.get("has_sms_number")),
        "is_emirati": bool_or_none(hit.get("is_emirati_agent")),
    }


def _licences(items):
    return [{"name": en(i.get("name")), "value": clean(i.get("value"))} for i in as_list(items)
            if isinstance(i, dict) and i.get("value")]


def _served(details):
    """{'property-for-rent/residential': True, ...} -> the category paths that are true."""
    return [path for path, on in as_dict(details).items() if on is True]


def parse_agent(payload, counts=None):
    """An agent in full. `counts` is {total, checked, truchecked}: the
    profile answer names the agent's listings only as three search filters,
    and the caller counts them the way the page does."""
    name = en(payload.get("name"))
    counts = as_dict(counts)
    return {
        "id": to_int(payload.get("id")),
        "slug": payload.get("slug"),
        "name": name,
        "name_ar": ar(payload.get("name"), name),
        "link": payload.get("agent_profile_url") or None,
        "photo": payload.get("profile_pic") or None,
        "bio": plain(en(payload.get("bio"))),
        "phone": clean(payload.get("mobile_number")) or clean(payload.get("phone_number")),
        "whatsapp": clean(payload.get("whatsapp_number")),
        "email": clean(payload.get("email")),
        "social": [{"name": key, "link": value} for key, value in as_dict(payload.get("social_media")).items() if value],
        "broker_number": clean(payload.get("brn")),
        "licences": _licences(payload.get("license_numbers")),
        "experience_years": to_int(payload.get("experience")),
        "languages": _dedupe(en(l) for l in as_list(payload.get("languages"))),
        "specialities": _dedupe(en(s) for s in as_list(payload.get("specialities"))),
        "service_areas": _dedupe(en(a) for a in as_list(payload.get("service_areas"))),
        "categories": _served(payload.get("category_details")),
        "listings_count": to_int(counts.get("total")),
        "checked_listings_count": to_int(counts.get("checked")),
        "truchecked_listings_count": to_int(counts.get("truchecked")),
        "agency": {
            "id": to_int(payload.get("agency_dbz_id")),
            "slug": payload.get("agency_slug") or None,
            "name": clean(payload.get("agency_name")),
            "link": f"{refs.SITE}/property-agencies/{payload['agency_slug']}/" if payload.get("agency_slug") else None,
            "logo": payload.get("agency_logo") or None,
        },
        "is_emirati": bool_or_none(payload.get("is_emirati_agent")),
        "is_profile_complete": bool_or_none(payload.get("profile_completed")),
        "created_at": when(payload.get("created_at")),
        "updated_at": when(payload.get("updated_at")),
    }


def parse_agency_row(hit):
    """One agency of the agency search."""
    name = en(hit.get("name"))
    return {
        "id": to_int(hit.get("dbz_id")),
        "slug": hit.get("slug"),
        "name": name,
        "name_ar": ar(hit.get("name"), name),
        "link": f"{refs.SITE}/property-agencies/{hit['slug']}/" if hit.get("slug") else None,
        "logo": hit.get("logo") or None,
        "agents_count": to_int(hit.get("agents_count")),
        "service_areas": _dedupe(en(a) for a in as_list(hit.get("service_areas"))),
        "has_phone_number": bool_or_none(hit.get("has_phone_number")),
        "has_email": bool_or_none(hit.get("has_email")),
    }


def parse_agency(payload, row=None, listings_count=None):
    """An agency in full. `row` is the agency's record of the agency search
    (it carries the number of agents), `listings_count` its listings on the
    site; both are the caller's to fetch."""
    name = en(payload.get("name"))
    row = as_dict(row)
    return {
        "id": to_int(payload.get("agency_id")),
        "uuid": payload.get("id") or None,
        "slug": payload.get("slug"),
        "name": name,
        "name_ar": ar(payload.get("name"), name),
        "link": payload.get("absolute_url") or None,
        "logo": payload.get("logo_v2") or payload.get("logo") or None,
        "description": plain(en(payload.get("description"))),
        "licences": _licences(payload.get("license_numbers")),
        "property_types": _dedupe(en(t) for t in as_list(payload.get("property_types"))),
        "service_areas": _dedupe(en(a) for a in as_list(payload.get("service_areas"))),
        "categories": _served(payload.get("category_details")),
        "agents_count": to_int(row.get("agents_count")),
        "listings_count": to_int(listings_count),
        "has_phone_number": bool_or_none(payload.get("has_phone_number")),
        "has_email": bool_or_none(payload.get("has_email")),
        "is_holiday_homes_agency": bool_or_none(payload.get("is_holiday_homes_agency")),
    }


# ---- projects ---------------------------------------------------------------------------

def _developer(dev):
    dev = as_dict(dev)
    if not dev:
        return None
    link = en(dev.get("absolute_url"))
    return {"id": to_int(dev.get("id")), "slug": dev.get("slug") or (link.rstrip("/").rsplit("/", 1)[-1] if link else None),
            "name": en(dev.get("name")), "link": link, "logo": g(dev, "logo", "main"),
            "address": en(dev.get("address")), "description": html_to_text(en(dev.get("description")) or "") or None}


def _payment_plans(plans):
    out = []
    for plan in as_list(plans):
        if not isinstance(plan, dict):
            continue
        steps = []
        breakdown = as_dict(plan.get("payment_breakdown"))
        for key in ("down_payment", "pre_handover_payment", "handover_payment", "post_handover_payment"):
            step = as_dict(breakdown.get(key))
            if not step or step.get("value_percentage") is None:
                continue
            steps.append({
                "name": en(step.get("name")), "slug": key, "percentage": number(step.get("value_percentage")),
                "payments_count": to_int(step.get("number_of_payments")),
                "installments": [{"description": en(i.get("description")), "percentage": number(i.get("value_percentage"))}
                                 for i in as_list(step.get("installments")) if isinstance(i, dict)],
            })
        out.append({"name": en(plan.get("name")), "type": plan.get("payment_type") or None, "steps": steps})
    return out


def _units(units):
    out = []
    for unit in as_list(units):
        if not isinstance(unit, dict):
            continue
        out.append({"name": en(unit.get("name")), "starting_price": money(unit.get("starting_from")),
                    "bedroom_types": [{
                        "name": en(d.get("sub_section_name")), "bedrooms": to_int(d.get("number_of_beds")),
                        "layouts": [{"name": clean(layout.get("layout_type")), "size_sqft": number(layout.get("size")) or None,
                                     "price": money(layout.get("price")),
                                     "floorplans": _dedupe(g(f, "main") for f in as_list(layout.get("floorplans")))}
                                    for layout in as_list(d.get("layout_types")) if isinstance(layout, dict)],
                    } for d in as_list(unit.get("details")) if isinstance(d, dict)]})
    return out


def _project(raw):
    name = en(raw.get("name"))
    slug = str(raw.get("slug") or "").strip("/") or None
    lat, lng = _coordinates(raw.get("coordinates") or raw.get("_geoloc"))
    return {
        "id": to_int(raw.get("id")),
        "slug": slug,
        "name": name,
        "name_ar": ar(raw.get("name"), name),
        "link": en(raw.get("absolute_url")),
        "starting_price": money(raw.get("starting_price")),
        "currency": CURRENCY,
        "status": en(raw.get("project_status")),
        "handover": clean(raw.get("handover_date")),
        "handover_year": to_int(raw.get("handover_year")),
        "completion_percentage": number(raw.get("completion_percentage")),
        "bedrooms": [to_int(b) for b in as_list(raw.get("bedrooms"))],
        "unit_types": _dedupe(en(u) for u in as_list(raw.get("unit_type_categories"))),
        "categories": _dedupe(path for block in as_list(raw.get("categories_v2")) if isinstance(block, dict)
                              for path in [_property_category(block)]),
        "description": html_to_text(en(raw.get("description")) or "") or None,
        "amenities": _dedupe(en(a.get("title")) if isinstance(a, dict) else clean(a) for a in as_list(raw.get("amenities"))),
        "location": {
            "id": to_int(g(raw, "location", "id")),
            "name": en(g(raw, "location", "name")),
            "city": en(g(raw, "city", "name")) or clean(g(raw, "site", "name") if isinstance(g(raw, "site", "name"), str)
                                                       else en(g(raw, "site", "name"))),
            "path": [en(p.get("name")) for p in as_list(raw.get("location_path")) if isinstance(p, dict)],
            "latitude": lat,
            "longitude": lng,
        },
        "developer": _developer(raw.get("developer")),
        "is_master_project": bool_or_none(raw.get("is_master_project")),
        "brochure_link": raw.get("brochure_url") or None,
        "photos": _dedupe(g(i, "main") for i in as_list(raw.get("images"))),
    }


def parse_project_row(hit):
    """One new project of the project search."""
    row = _project(hit)
    row.update({
        "downpayment_percentage": number(g(hit, "downpayment", "value")),
        "pre_handover_percentage": number(g(hit, "pre_handover_payment", "value")),
        "offplan_listings_count": to_int(hit.get("offplan_listings_count")),
        "is_past_handover": bool_or_none(hit.get("is_past_handover")),
        "handover_at": when(hit.get("handover")),
        "posted_at": when(hit.get("posted_date")),
    })
    return row


def parse_project(payload):
    """A new project in full."""
    row = _project(payload)
    row.update({
        "payment_plans": _payment_plans(payload.get("payment_plans")),
        "units": _units(payload.get("project_unit_details")),
        "master_plan_photos": _dedupe(g(i, "main") for i in as_list(payload.get("master_plan_images"))),
        "sub_projects": [{"name": en(c.get("name")), "link": en(c.get("absolute_url"))}
                         for c in as_list(payload.get("child_projects")) if isinstance(c, dict)],
        "has_whatsapp": bool_or_none(payload.get("has_cpl_whatsapp")),
    })
    return row


# ---- sellers, businesses, reviews -------------------------------------------------------------

def parse_seller(payload, uuid):
    """A seller's public profile and one page of their listings."""
    results = as_dict(payload.get("results"))
    seller = as_dict(results.get("seller_details"))
    listings = []
    for item in as_list(results.get("listings")):
        if not isinstance(item, dict):
            continue
        object_id = str(item.get("object_id") or "")
        listings.append({
            "id": to_int(object_id.rsplit(":", 1)[-1]) if object_id else None,
            "title": clean(item.get("name")),
            "link": item.get("link") or None,
            "price": money(item.get("price")),
            "currency": CURRENCY,
            "category_names": [clean(n) for n in as_list(item.get("category_names"))],
            "photo": item.get("photo") or None,
            "photos_count": to_int(item.get("photos_count")),
        })
    return {
        "id": uuid,
        "name": clean(seller.get("name")),
        "link": f"{refs.SITE}/public-profile/{uuid}/",
        "photo": seller.get("photo_url") or None,
        "is_private": bool_or_none(seller.get("is_private")),
        "is_active": bool_or_none(seller.get("is_active")),
        "is_verified_user": bool_or_none(seller.get("is_verified_user")),
        "joined_at": when(seller.get("join_date")),
        "listings_count": to_int(payload.get("count")),
        "listings": listings,
    }


def parse_business(payload):
    """A business profile."""
    address = as_dict(payload.get("address"))
    lat, lng = None, None
    point = g(address, "neighborhood", "coordinates")
    if isinstance(point, dict):
        lat, lng = _coordinates({"lat": point.get("lat", point.get("latitude")),
                                 "lng": point.get("lng", point.get("longitude"))})
    socials = {key: value for key, value in as_dict(payload.get("socials")).items() if value}
    return {
        "id": payload.get("id"),
        "name": clean(payload.get("name")),
        "link": f"{refs.SITE}/business-profile/{payload['id']}/" if payload.get("id") else None,
        "short_link": payload.get("short_url") or None,
        "description": plain(payload.get("description")),
        "logo": payload.get("logo") or None,
        "cover_photo": payload.get("cover_photo") or None,
        "rating": number(payload.get("rating")) or None,
        "reviews_count": to_int(payload.get("reviews_count")),
        "address": {
            "street": clean(address.get("street_address")),
            "neighbourhood": en(g(address, "neighborhood", "name")),
            "emirate": clean(address.get("emirate")),
            "latitude": lat,
            "longitude": lng,
        },
        "website": socials.pop("website", None),
        "phone": clean(payload.get("mobile_number")),
        "social": [{"name": key, "link": value} for key, value in socials.items()],
        "owner": {"id": g(payload, "owner", "id"), "name": clean(g(payload, "owner", "name")),
                  "photo": g(payload, "owner", "profile_image") or None},
        "is_storefront_active": bool_or_none(payload.get("is_storefront_active")),
        "joined_at": when(payload.get("joining_date")),
    }


def _cursor_of(link):
    """The `cursor` of the answer's `next` link, or None on the last page."""
    if not isinstance(link, str) or "cursor=" not in link:
        return None
    return unquote(link.split("cursor=", 1)[1].split("&", 1)[0]) or None


def parse_reviews(payload):
    """A business's reviews (newest first, as the site lists them)."""
    reviews = []
    for item in as_list(payload.get("reviews")):
        if not isinstance(item, dict):
            continue
        anonymous = bool_or_none(item.get("reviewed_anonymously"))
        reviews.append({
            "id": item.get("review_id"),
            "rating": number(item.get("review_score")),
            "text": plain(item.get("review_message")),
            "posted_ago": clean(item.get("posted_on")),
            "reviewed_as": item.get("reviewed_as") or None,
            "tags": _dedupe(clean(c.get("chip_description_en")) for c in as_list(item.get("interaction_chips"))
                            if isinstance(c, dict)),
            "listing_id": to_int(item.get("listing_id")),
            "category_id": to_int(item.get("category_id")),
            "reviewer": {
                "id": None if anonymous else item.get("reviewed_by"),
                "name": clean(item.get("reviewed_by_user_name")),
                "photo": item.get("reviewed_by_user_image") or None,
                "is_verified": bool_or_none(item.get("reviewed_by_user_verified")),
                "is_anonymous": anonymous,
            },
            "replies": [{"text": multiline(r.get("message") or r.get("reply_message")),
                         "posted_ago": clean(r.get("posted_on"))}
                        for r in as_list(item.get("reply_messages")) if isinstance(r, dict)],
        })
    return {
        "rating": number(payload.get("review_score")) or None,
        "reviews_count": to_int(payload.get("total_number_of_reviews")),
        "reviews": reviews,
        "next_cursor": _cursor_of(payload.get("next")),
    }


# ---- locations, suggestions -------------------------------------------------------------------

def parse_location(hit):
    """One location of the location search: the id the property and agent filters take."""
    counts = as_dict(hit.get("category_listings_count"))
    coords = as_list(hit.get("coords"))
    lat, lng = _coordinates({"lat": coords[1], "lng": coords[0]}) if len(coords) == 2 else (None, None)
    name = en(hit.get("name"))
    return {
        "id": to_int(hit.get("id")),
        "uuid": hit.get("uuid"),
        "name": name,
        "name_ar": ar(hit.get("name"), name),
        "slug": hit.get("slug"),
        "type": hit.get("type"),
        "city": en(g(hit, "city", "name")),
        "city_id": to_int(g(hit, "city", "id")),
        "parent_id": to_int(hit.get("parent_id")),
        "path": _dedupe([clean(n) for n in as_list(g(hit, "parents", "en"))] + [name]),
        "latitude": lat,
        "longitude": lng,
        "listings": {
            "rent": to_int(counts.get("property-for-rent")),
            "sale": to_int(counts.get("property-for-sale")),
            "off_plan": to_int(g(hit, "ranking", "listing_count_off-plan")),
            "new_projects": to_int(g(hit, "ranking", "listing_count_new-projects")),
        },
    }


def parse_suggestion(hit):
    """One search suggestion with the number of listings each section has for it."""
    counts = []
    for key, value in hit.items():
        if isinstance(value, dict) and "exact_nb_hits" in value:
            counts.append({"section": key[:-len(".com")] if key.endswith(".com") else key,
                           "listings_count": to_int(value.get("exact_nb_hits"))})
    return {"query": clean(hit.get("query")), "popularity": to_int(hit.get("popularity")), "sections": counts}
