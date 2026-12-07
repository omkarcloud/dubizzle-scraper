"""Reference resolvers and the names of dubizzle's search indexes.

ONE param per input: every resolver takes the id the site shows OR a full
dubizzle link and returns one canonical text (a ValueError carries the
message for the caller).

    listing    a listing number (100823333), its uuid (32 hex digits, dashes
               allowed) or its link. A link of a car, a classified ad or a job
               ends in `---<uuid>/`; a property link ends in a number that is
               not the listing's id, so a property is kept as its link.
    agent      an agent number (191110), slug (lorana-properties-191110) or link
    agency     an agency number (300393), slug or link
    project    a project number (10653), `developer/project` slug or link
    seller     a seller's uuid or public-profile link
    business   a business's uuid or business-profile link

The value tables (cities, body types, amenities ...) are in tables.py.
"""
import re
from urllib.parse import urlsplit

from dubizzle import tables

SITE = "https://uae.dubizzle.com"
DOMAIN = "dubizzle.com"
CURRENCY = "AED"

UUID_RE = re.compile(r"^[0-9a-f]{32}$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PATH_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)*$")
LISTING_TAIL_RE = re.compile(r"---([0-9a-f]{32})$")
MAX_REF = 400

# ---- search indexes ------------------------------------------------------------------
# public sort name -> the index that serves it (the site's own sort options).

CAR_SORTS = {
    "popular": "by_products_desc_motors.com",
    "newest": "by_added_desc_motors.com",
    "oldest": "by_added_asc_motors.com",
    "price_asc": "by_price_asc_motors.com",
    "price_desc": "by_price_desc_motors.com",
    "kilometers_asc": "by_kilometers_asc_motors.com",
    "kilometers_desc": "by_kilometers_desc_motors.com",
    "year_desc": "by_year_desc_motors.com",
    "year_asc": "by_year_asc_motors.com",
}
RENTAL_SORTS = {
    "popular": "rental-cars.com",
    "newest": "by_added_desc_rental-cars.com",
    "oldest": "by_added_asc_rental-cars.com",
    "daily_price_asc": "by_daily_price_asc_rental-cars.com",
    "daily_price_desc": "by_daily_price_desc_rental-cars.com",
    "monthly_price_asc": "by_monthly_price_asc_rental-cars.com",
    "monthly_price_desc": "by_monthly_price_desc_rental-cars.com",
}
CLASSIFIED_SORTS = {
    "popular": "classified.com",
    "newest": "by_added_desc_classified.com",
    "oldest": "by_added_asc_classified.com",
    "price_asc": "by_price_asc_classified.com",
    "price_desc": "by_price_desc_classified.com",
}
JOB_SORTS = {       # the site lists an oldest-first index too; it does not exist (HTTP 404, 2026-12-05)
    "popular": "jobs.com",
    "newest": "by_added_desc_jobs.com",
}
LISTING_SORTS = {
    "relevance": "all_default.com",
    "newest": "by_added_desc_all.com",
    "price_asc": "by_price_asc_all.com",
}
PROJECT_SORTS = {
    "popular": "property_new_projects.com",
    "newest": "by_posted_desc_property_new_projects.com",
    "handover": "by_handover_asc_property_new_projects.com",
    "price_asc": "by_starting_price_asc_property_new_projects.com",
    "price_desc": "by_starting_price_desc_property_new_projects.com",
    "downpayment_asc": "by_downpayment_asc_property_new_projects.com",
}
# public sort name -> what the site puts in front of a property section's index
PROPERTY_SORTS = {
    "popular": "by_verification_feature_asc_",
    "verified": "by_verified_first_",
    "newest": "",
    "oldest": "by_added_asc_",
    "price_asc": "by_price_asc_",
    "price_desc": "by_price_desc_",
}
ALL_INDEX = "all.com"                       # every listing of the site, by id or uuid
AGENTS_INDEX = "property-agents-ranking.com"
AGENCIES_INDEX = "property-agencies.com"
LOCATIONS_INDEX = "by_property_listings_count_desc_locations.com"
CAR_NAMES_INDEX = "used-cars-mmt-suggestion.com"       # every car make, model and trim the site knows
SUGGESTION_INDEXES = {
    "all": "dubizzle_query_suggestions",
    "motors": "motors.com_query_suggestions",
    "classifieds": "classified.com_query_suggestions",
    "jobs": "jobs.com_query_suggestions",
}

# ---- property sections ---------------------------------------------------------------
# (purpose, category) -> the section's slug path; its index is the path with dashes + ".com"
PROPERTY_SECTIONS = {
    ("rent", "residential"): "property-for-rent/residential",
    ("rent", "commercial"): "property-for-rent/commercial",
    ("rent", "rooms"): "property-for-rent/rooms-for-rent-flatmates",
    ("rent", "short-term-daily"): "property-for-rent/short-term-daily",
    ("rent", "short-term-monthly"): "property-for-rent/short-term",
    ("sale", "residential"): "property-for-sale/residential",
    ("sale", "commercial"): "property-for-sale/commercial",
    ("sale", "land"): "property-for-sale/land",
    ("sale", "multiple-units"): "property-for-sale/multiple-units",
}
PROPERTY_PURPOSES = ("rent", "sale")
PROPERTY_CATEGORIES = ("residential", "commercial", "rooms", "short-term-daily", "short-term-monthly", "land",
                       "multiple-units")
COMPLETION_STATUSES = {"ready": "completed", "off-plan": "off_plan"}
AGENT_PURPOSES = {"rent": "property-for-rent/residential", "sale": "property-for-sale/residential"}


def property_section(purpose, category):
    """The slug path of a purpose + category, or ValueError naming the
    categories that purpose has."""
    path = PROPERTY_SECTIONS.get((purpose, category))
    if not path:
        have = ", ".join(c for p, c in PROPERTY_SECTIONS if p == purpose)
        raise ValueError(f"category '{category}' is not offered for {purpose}; use one of: {have}")
    return path


def property_index(section, sort="popular"):
    return PROPERTY_SORTS[sort] + section.replace("/", "-") + ".com"


def property_types(section):
    """The property types the site lists under a section (slugs)."""
    return tables.PROPERTY_TYPES.get(section) or []


def amenity_ids(purpose):
    return tables.RENT_AMENITIES if purpose == "rent" else tables.SALE_AMENITIES


def section_of(path):
    """'motors/used-cars/toyota' -> 'motors' (the first segment of a category path)."""
    return (path or "").split("/", 1)[0]


# ---- resolvers -----------------------------------------------------------------------

def _text(value, what):
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{what} must not be empty")
    if len(text) > MAX_REF:
        raise ValueError(f"{what} must be at most {MAX_REF} characters")
    return text


def _is_link(text):
    low = text.lower()
    return low.startswith(("http://", "https://")) or DOMAIN in low.split("/", 1)[0]


def _split(text, what):
    """(host, path segments) of a dubizzle link; ValueError for another site's."""
    parts = urlsplit(text if "://" in text else "https://" + text)
    host = (parts.hostname or "").lower()
    if host != DOMAIN and not host.endswith("." + DOMAIN):
        raise ValueError(f"{what} must be an id or a dubizzle.com link, not a link to {host or 'another site'}")
    segments = [s for s in parts.path.split("/") if s]
    if segments and segments[0] in ("en", "ar"):
        segments = segments[1:]
    return host, segments


def _uuid(text):
    hexed = text.lower().replace("-", "")
    return hexed if UUID_RE.match(hexed) else None


def dashed(uuid_hex):
    """'b69562276161...' -> 'b6956227-6161-4bab-8a2c-6dba025b9516' (how properties and profiles write a uuid)."""
    h = uuid_hex.replace("-", "")
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def resolve_listing(value):
    """A listing number, uuid or link -> 'id:<number>', 'uuid:<32 hex>' or,
    for a property link, 'link:https://<host>/<path>/'."""
    text = _text(value, "listing")
    if text.isdigit():
        if len(text) > 12:
            raise ValueError("listing: a listing number has at most 12 digits")
        return f"id:{int(text)}"
    found = _uuid(text)
    if found:
        return f"uuid:{found}"
    if not _is_link(text):
        raise ValueError("listing must be a listing number, a listing uuid (32 hex digits) or a dubizzle.com link")
    host, segments = _split(text, "listing")
    if not segments:
        raise ValueError("listing: this link is not a listing page")
    if host == DOMAIN and segments[0] == "s":
        raise ValueError("listing: a short link (dubizzle.com/s/...) cannot be read; send the listing's full link, "
                         "its number or its uuid")
    tail = LISTING_TAIL_RE.search(segments[-1])
    if tail:
        return f"uuid:{tail.group(1)}"
    if segments[0].startswith("property-for-") and len(segments) >= 5 and re.search(r"-\d+-\d+$", segments[-1]):
        return f"link:https://{host}/{'/'.join(segments)}/"
    raise ValueError("listing: this link is not a listing page")


def resolve_listings(value):
    """'100823333, <uuid>, <link>' -> the resolved listings, in order, repeats dropped (at most MAX_LOOKUP)."""
    text = str(value or "").strip()
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        raise ValueError("listings must hold at least one listing number, uuid or link")
    if len(parts) > MAX_LOOKUP:
        raise ValueError(f"listings takes at most {MAX_LOOKUP} values")
    out = []
    for part in parts:
        ref = resolve_listing(part)
        if ref not in out:
            out.append(ref)
    return out


MAX_LOOKUP = 300      # 300 ids in one search call answered all of them (2026-12-05); more was not tried


def _numbered(value, what, marker, example):
    """A number, a `<slug>-<number>` slug or a /<marker>/<slug>/ link -> the
    number as text, or the slug."""
    text = _text(value, what)
    if _is_link(text):
        _, segments = _split(text, what)
        if marker not in segments or segments.index(marker) + 1 >= len(segments):
            raise ValueError(f"{what}: this link is not a /{marker}/ page")
        text = segments[segments.index(marker) + 1]
    text = text.lower().strip("/")
    if text.isdigit():
        return str(int(text))
    if SLUG_RE.match(text) and re.search(r"-\d+$", text):
        return text
    raise ValueError(f"{what} must be a number, a slug such as {example} or a dubizzle.com link")


def resolve_agent(value):
    return _numbered(value, "agent", "property-agents", "lorana-properties-191110")


def resolve_agency(value):
    return _numbered(value, "agency", "property-agencies", "lorana-properties-300393")


def resolve_project(value):
    """A project number, 'developer/project' slug or /new-projects/ link ->
    the number as text or 'developer/project'."""
    text = _text(value, "project")
    if _is_link(text):
        _, segments = _split(text, "project")
        if "new-projects" not in segments or len(segments) < segments.index("new-projects") + 3:
            raise ValueError("project: this link is not a /new-projects/<developer>/<project>/ page")
        at = segments.index("new-projects")
        text = "/".join(segments[at + 1:at + 3])
    text = text.lower().strip("/")
    if text.isdigit():
        return str(int(text))
    if PATH_RE.match(text) and text.count("/") == 1:
        return text
    raise ValueError("project must be a project number, a developer/project slug such as "
                     "reportage-properties-developer/reportage-hills, or a dubizzle.com link")


def _profile(value, what, marker):
    text = _text(value, what)
    if _is_link(text):
        _, segments = _split(text, what)
        if marker not in segments or segments.index(marker) + 1 >= len(segments):
            raise ValueError(f"{what}: this link is not a /{marker}/ page")
        text = segments[segments.index(marker) + 1]
    found = _uuid(text)
    if not found:
        raise ValueError(f"{what} must be a uuid (32 hex digits) or a dubizzle.com /{marker}/ link")
    return dashed(found)


def resolve_seller(value):
    return _profile(value, "seller", "public-profile")


def resolve_business(value):
    return _profile(value, "business", "business-profile")


def resolve_category(value):
    """A category path as the site's links write it: 'motors/used-cars/toyota',
    'classified/mobile-phones-pdas', or the listing page's link."""
    text = _text(value, "category")
    if _is_link(text):
        _, segments = _split(text, "category")
        text = "/".join(segments)
    text = text.lower().strip("/")
    if not PATH_RE.match(text):
        raise ValueError("category must be a category path such as classified/mobile-phones-pdas/mobile-phones")
    if section_of(text) not in tables.SECTIONS:
        raise ValueError(f"category must start with one of: {', '.join(sorted(tables.SECTIONS))}")
    return text


def resolve_slug(value, what):
    text = _text(value, what).lower()
    if not SLUG_RE.match(text):
        raise ValueError(f"{what} must be a slug as the site's links write it (letters, digits and dashes)")
    return text
