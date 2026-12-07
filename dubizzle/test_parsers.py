"""Offline tests for the dubizzle parsers and reference resolvers.

    python -m pytest dubizzle/test_parsers.py -q

Fixtures are real answers of the site's search service and JSON API captured
2026-12-05 (dubizzle/fixtures/): every parser runs against its happy
fixture, a sparse one and the empty / not-found one. No network.
"""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dubizzle import parsers as P, refs  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")


def fixture(name):
    with open(os.path.join(FX, name), encoding="utf-8") as f:
        return json.load(f) if name.endswith(".json") else f.read()


def answer(name):
    """The one search answer of a fixture ({hits, nbHits, nbPages, ...})."""
    return fixture(name)["results"][0]


def rows(name, parse):
    return P.rows_of(answer(name), parse)


def _walk(value, key=None):
    """(key, value) of every field of a parsed answer, nested ones included."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield k, v
            yield from _walk(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v, key)


def check_rules(parsed):
    """The response rules every parsed answer keeps: snake_case keys, `link`
    not `url`, ISO dates in *_at fields, booleans named as questions, no
    Arabic copy of an English label left as a {en, ar} dict, no HTML."""
    for key, value in _walk(parsed):
        assert SNAKE.match(key), key
        assert "url" not in key.split("_"), key
        if key.endswith("_at") and value is not None:
            assert isinstance(value, str) and ISO.match(value), (key, value)
        if isinstance(value, bool) and key != "value":       # `value` of a {name, slug, value} detail row
            assert key.startswith(("is_", "has_", "can_")), key
        if isinstance(value, dict):
            assert set(value) != {"en", "ar"}, key
        if isinstance(value, str) and key in ("description", "bio", "text"):
            assert "<br" not in value and "&amp;" not in value, key


IDENTITY = ["id", "uuid", "title"]

ROW_PARSERS = [
    ("search_cars.json", P.parse_car_row, 5),
    ("search_rental_cars.json", P.parse_rental_row, 3),
    ("search_classifieds.json", P.parse_classified_row, 3),
    ("search_jobs.json", P.parse_job_row, 3),
    ("search_listings.json", P.parse_listing_row, 3),
    ("search_properties.json", P.parse_property_row, 3),
    ("search_agents.json", P.parse_agent_row, 2),
    ("search_agencies.json", P.parse_agency_row, 2),
    ("search_projects.json", P.parse_project_row, 3),
    ("locations.json", P.parse_location, 10),
    ("suggestions.json", P.parse_suggestion, 20),
    ("lookup_car.json", P.parse_listing_row, 1),
    ("lookup_property.json", P.parse_listing_row, 1),
]
ALL_ROW_PARSERS = sorted({parse for _, parse, _ in ROW_PARSERS}, key=lambda f: f.__name__)


# ---- every row parser on every search fixture -----------------------------------------

@pytest.mark.parametrize("name,parse,count", ROW_PARSERS, ids=[r[0] for r in ROW_PARSERS])
def test_rows_follow_the_response_rules(name, parse, count):
    parsed = rows(name, parse)
    assert len(parsed) == count
    for row in parsed:
        check_rules(row)
    assert len({json.dumps(r, sort_keys=True, default=str) for r in parsed}) == count      # no row repeated
    keys = [list(r) for r in parsed]
    assert all(k == keys[0] for k in keys)                                                  # one shape for every row


@pytest.mark.parametrize("parse", ALL_ROW_PARSERS, ids=lambda f: f.__name__)
def test_a_row_with_nothing_keeps_its_keys(parse):
    full = parse(answer({
        P.parse_car_row: "search_cars.json", P.parse_rental_row: "search_rental_cars.json",
        P.parse_classified_row: "search_classifieds.json", P.parse_job_row: "search_jobs.json",
        P.parse_listing_row: "search_listings.json", P.parse_property_row: "search_properties.json",
        P.parse_agent_row: "search_agents.json", P.parse_agency_row: "search_agencies.json",
        P.parse_project_row: "search_projects.json", P.parse_location: "locations.json",
        P.parse_suggestion: "suggestions.json"}[parse])["hits"][0])
    empty = parse({})
    assert list(empty) == list(full)                    # a missing value is a null under its key, never a missing key
    for key, value in empty.items():
        assert value in (None, [], "AED", {}) or isinstance(value, dict), (key, value)


@pytest.mark.parametrize("name", ["search_cars_empty.json", "lookup_not_found.json"])
def test_an_empty_answer_is_an_empty_page(name):
    result = answer(name)
    assert P.rows_of(result, P.parse_car_row) == []
    assert P.pagination_of(result, 1, 50) == {"page": 1, "items_per_page": 50, "total_pages": 0, "total_count": 0}


def test_pagination_reads_the_pages_the_search_serves():
    result = answer("search_classifieds.json")
    block = P.pagination_of(result, 3, 50)
    assert block["page"] == 3 and block["items_per_page"] == 50
    assert block["total_count"] == result["nbHits"] == 40975
    assert block["total_pages"] == result["nbPages"]        # the site's own depth, not total / page size
    assert P.pagination_of({"nbHits": 120}, 1, 50)["total_pages"] == 3     # no nbPages: computed


# ---- listing rows -------------------------------------------------------------------

def test_car_row():
    car = rows("search_cars.json", P.parse_car_row)[0]
    assert list(car)[:3] == IDENTITY
    assert (car["id"], car["uuid"]) == (100823333, "82a4fc0219c946e292da287a6818d9f1")
    assert car["title"] == "TANK 500 Signature 2027 GCC Specs"
    assert car["link"].startswith("https://dubai.dubizzle.com/motors/used-cars/tank/500/")
    assert (car["price"], car["currency"]) == (158000, "AED")
    assert (car["make"], car["model"], car["trim"], car["year"], car["kilometers"]) == ("TANK", "500", "Signature", 2027, 0)
    assert car["specs"]["body_type"] == "SUV" and car["specs"]["regional_specs"] == "GCC Specs"
    assert set(car["features"]) == set(P.CAR_FEATURES)
    assert car["category"] == {"id": 3202, "name": "500", "path": "motors/used-cars/tank/500",
                               "names": ["Motors", "Used Cars", "TANK", "500"]}
    assert car["location"]["city"] == "Dubai"
    assert car["location"]["path"] == ["UAE", "Dubai", "Ras Al Khor", "Ras Al Khor Industrial"]
    assert car["location"]["location_ids"] == [4, 199, 92, 62422]
    assert car["seller"]["type"] == "dealer" and car["seller"]["dealer_id"] == 2192
    assert car["seller"]["id"] == "ad29a2fa-de45-4726-83a5-9a92773ad028"
    assert car["posted_at"] == "2026-12-05T09:02:46Z"
    assert car["photos"] and all(p.startswith("https://") for p in car["photos"])
    # a spec lifted into `specs` is not repeated in `details`
    assert not {row["slug"] for row in car["details"]} & {slug for _, slug in P.CAR_SPECS}


def test_rental_row_has_period_prices_and_no_sale_price():
    car = rows("search_rental_cars.json", P.parse_rental_row)[0]
    assert "price" not in car
    assert (car["daily_price"], car["weekly_price"], car["monthly_price"]) == (34, None, None)
    assert car["currency"] == "AED" and car["rental_periods"] == ["daily"]
    assert (car["make"], car["model"], car["year"]) == ("Chery", "Arrizo 5", 2026)


def test_classified_row():
    ad = rows("search_classifieds.json", P.parse_classified_row)[0]
    assert (ad["id"], ad["title"], ad["price"]) == (101158195, "IPHONE 18 Pro MAX", 480)
    assert ad["category"]["path"] == "classified/mobile-phones-pdas/mobile-phones/apple-iphone"
    assert ad["category"]["names"][0] == "Classifieds"
    assert {"name": "Age", "slug": "age", "value": "Brand New"} in ad["details"]
    assert ad["is_trusted_seller"] is False


def test_job_row_has_no_price():
    job = rows("search_jobs.json", P.parse_job_row)[0]
    assert "price" not in job and "currency" not in job
    assert job["role"] == "Restaurant General Manager" and job["company_name"] == "FHS Food Restaurant"
    assert (job["employment_type"], job["experience"], job["monthly_salary"]) == ("Full Time", "1-2 Years", "2,000 - 3,999")
    assert job["is_remote"] is False and job["is_cv_required"] is False
    assert job["benefits"] == [] and job["skills"] == []


def test_property_row():
    home = rows("search_properties.json", P.parse_property_row)[0]
    assert (home["id"], home["uuid"]) == (28235600, "a9d2d696-5a3f-4208-9004-f440b98e49fc")
    assert (home["purpose"], home["property_type"]) == ("rent", "apartmentflat")
    assert home["category"]["path"] == "property-for-rent/residential/apartmentflat"
    assert home["category"]["names"] == ["Property for Rent", "Residential", "Apartment"]
    assert (home["price"], home["rent_period"], home["bedrooms"], home["bathrooms"], home["size_sqft"]) == (
        52000, "Yearly", 1, 2, 700)
    assert home["is_furnished"] is False and home["listed_by"] == "landlord"
    assert home["agent"]["id"] == 205300 and home["agent"]["link"].endswith("-205300/")
    assert home["agency"]["id"] == 301329


def test_property_row_coordinates_are_swapped_back():
    # the search index stores a property's latitude under `lng` and its longitude under `lat`
    hit = answer("search_properties.json")["hits"][0]
    assert hit["_geoloc"]["lat"] > 40 > hit["_geoloc"]["lng"]
    home = P.parse_property_row(hit)
    assert 22 < home["location"]["latitude"] < 27 and 51 < home["location"]["longitude"] < 57


def test_listing_row_names_its_kind():
    listing = rows("search_listings.json", P.parse_listing_row)[0]
    assert listing["kind"] == "motors"
    car = rows("lookup_car.json", P.parse_listing_row)[0]
    assert car["kind"] == "car" and car["id"] == 100823333
    home = rows("lookup_property.json", P.parse_listing_row)[0]
    assert home["kind"] == "property" and home["id"] == 28226981
    assert home["uuid"] == "b6956227-6161-4bab-8a2c-6dba025b9516"
    assert home["link"].startswith("https://dubai.dubizzle.com/property-for-rent/")
    assert list(home) == list(car)                       # a property row has the same keys as any other
    assert {"name": "Bedrooms", "slug": "bedrooms", "value": 2} in home["details"]


@pytest.mark.parametrize("path,kind", [
    ("motors/used-cars/toyota/prado", "car"), ("motors/rental-cars/kia", "rental-car"),
    ("motors/motorcycles", "motors"), ("jobs/accounting-finance", "job"), ("jobs-wanted", "job"),
    ("classified/pets", "classified"), ("community/classes", "community")])
def test_kind_of(path, kind):
    paths = [path.rsplit("/", n)[0] for n in range(path.count("/"), -1, -1)]
    assert P.kind_of({"category_v2": {"slug_paths": paths}}) == kind
    assert P.kind_of({"category_v2": {"slug_paths": list(reversed(paths))}}) == kind     # deepest first, too


# ---- listing details ----------------------------------------------------------------

def test_car_details_with_the_seller_block():
    car = P.parse_car(fixture("car.json"), fixture("car_seller.json"))
    check_rules(car)
    assert list(car)[:3] == IDENTITY
    assert (car["id"], car["uuid"], car["price"], car["currency"]) == (
        100823333, "82a4fc0219c946e292da287a6818d9f1", 158000, "AED")
    assert (car["make"], car["model"], car["trim"], car["year"], car["kilometers"]) == ("TANK", "500", "Signature", 2027, 0)
    assert car["category"]["path"] == "motors/used-cars/tank/500" and car["category"]["id"] == 3202
    assert car["location"]["path"] == ["UAE", "Dubai", "Ras Al Khor", "Ras Al Khor Industrial"]
    assert car["location"]["location_ids"] == [4, 199, 92, 62422]            # widest first, like the path
    assert 25 < car["location"]["latitude"] < 26 and 55 < car["location"]["longitude"] < 56
    assert car["inspection_status"] == "request_inspection"
    assert (car["posted_at"], car["expires_at"]) == ("2026-12-05T09:02:46Z", "2027-01-04T09:02:46Z")
    assert car["photos_count"] == 15 == len(car["photos"])
    seller = car["seller"]
    assert seller["name"] == "AL MARID USED CARS" and seller["phone"] == "+971509777299"
    assert seller["is_dealer"] is True and seller["dealer_id"] == 2192 and seller["active_listings"] == 44
    assert seller["link"] is None                           # this dealer hides the public profile
    assert seller["joined_at"] == "2011-03-26T18:12:56Z"


def test_car_details_without_the_seller_block_has_no_phone():
    car = P.parse_car(fixture("car.json"))
    assert car["seller"]["phone"] is None and car["seller"]["has_phone_number"] is True
    assert car["seller"]["name"] == "AL MARID USED CARS"


def test_classified_details():
    ad = P.parse_classified(fixture("classified.json"))
    check_rules(ad)
    assert (ad["id"], ad["title"], ad["price"]) == (101107252, "Iphone 16 pro max 256 GB TRA", 3000)
    assert ad["stock_level"] == "out_of_stock" and ad["return_policy_days"] == 14
    assert ISO.match(ad["estimated_delivery_at"])
    assert len(ad["variations"]) == 7
    first = ad["variations"][0]
    assert first["name"] == "Model" and first["slug"] == "model"
    assert first["options"][0]["value"] == "iPhone 16 Pro Max" and first["options"][0]["price"] == 3000
    assert first["options"][0]["listing_id"] == 101107252
    assert ad["seller"]["name"] == "Jawad Arif" and ad["seller"]["phone"] is None
    assert ad["seller"]["link"] == "https://uae.dubizzle.com/public-profile/96b15ae9-cfac-4237-89df-4acb9074159f/"


def test_classified_without_photos_is_sparse_and_its_description_is_plain_text():
    ad = P.parse_classified(fixture("classified_no_photos.json"))
    check_rules(ad)
    assert ad["id"] == 14088068 and ad["photos"] == [] and ad["photos_count"] == 0
    assert "<br>" in fixture("classified_no_photos.json")["listing"]["description"]
    assert "Product specifications:\n- Age: Brand New" in ad["description"]


def test_job_details():
    job = P.parse_job(fixture("job.json"), fixture("job_seller.json"))
    check_rules(job)
    assert "price" not in job and "currency" not in job
    assert (job["id"], job["title"]) == (101186257, "Accountant & Commercial Executive")
    assert (job["role"], job["company_name"]) == ("Accountant", "Anhar Alhayat")
    assert (job["employment_type"], job["experience"], job["education"], job["monthly_salary"]) == (
        "Full Time", "2-5 Years", "Bachelors Degree", "4,000 - 5,999")
    assert job["is_remote"] is False and job["is_company_confidential"] is False
    assert job["seller"]["phone"] is None                   # the site hands out no phone for a job (an empty text)


@pytest.mark.parametrize("parse", [P.parse_car, P.parse_classified, P.parse_job])
def test_a_listing_with_nothing_keeps_its_keys(parse):
    name = {P.parse_car: "car.json", P.parse_classified: "classified.json", P.parse_job: "job.json"}[parse]
    assert list(parse({})) == list(parse(fixture(name)))
    assert list(parse({"listing": None, "lister": None, "leads": None})) == list(parse(fixture(name)))


# ---- property details ---------------------------------------------------------------

def test_property_for_rent():
    home = P.parse_property(fixture("property_rent.json"))
    check_rules(home)
    assert list(home)[:3] == IDENTITY
    assert (home["id"], home["uuid"]) == (28226981, "b6956227-6161-4bab-8a2c-6dba025b9516")
    assert (home["reference"], home["external_id"]) == ("Bayut-S-5096-SW", 17232724)
    assert (home["purpose"], home["property_type"]) == ("rent", "apartmentflat")
    assert home["category"] == {"id": 24, "name": "Apartment", "path": "property-for-rent/residential/apartmentflat",
                                "names": ["Property for Rent", "Residential", "Apartment"]}
    assert (home["price"], home["currency"], home["rent_period"]) == (220000, "AED", "Yearly")
    assert (home["bedrooms"], home["bathrooms"], home["size_sqft"], home["is_furnished"]) == (2, 3, 1546, True)
    assert home["listed_by"] == "agent" and home["completion_status"] is None
    assert home["phone"] == "+971504819476" and home["email"] == "shafraz.habeeb@loranaproperties.com"
    assert home["location"] == {"city": "Dubai", "neighbourhood": "DIFC", "building": "Burj Daman",
                                "path": ["UAE", "Dubai", "DIFC", "Burj Daman"], "location_ids": [3, 199, 59, 73032],
                                "latitude": 25.211061, "longitude": 55.28204}
    assert home["agent"]["id"] == 191110 and home["agent"]["broker_number"] == "74033"
    assert "Residential Sales" in home["agent"]["specialities"] and "Dubai" in home["agent"]["service_areas"]
    assert home["agency"]["id"] == 300393 and home["agency"]["link"].endswith("/lorana-properties-300393/")
    assert {"name": "RERA", "slug": "rera_registration_number", "value": "57500"} in home["permits"]
    assert home["is_verified"] is True and home["verification_state"] == "checked"
    assert home["availability"] is None                     # the site's "Unknown"
    assert home["posted_at"] == "2026-11-17T12:24:34Z" and home["photos_count"] == 17
    assert home["project"] is None


def test_property_for_sale_off_plan_names_its_project():
    home = P.parse_property(fixture("property_sale.json"))
    check_rules(home)
    assert (home["purpose"], home["property_type"], home["price"]) == ("sale", "apartment", 4847580)
    assert home["rent_period"] is None and home["completion_status"] == "off-plan"
    assert home["project"] == {"name": "Eden House Za'abeel",
                               "link": "https://dubai.dubizzle.com/new-projects/hh-development/eden-house-zaabeel/",
                               "developer": "H&H Development", "handover": "Q4 2028", "completion_percentage": 0,
                               "status": "Under Construction"}


def test_property_of_a_landlord_is_sparse():
    home = P.parse_property(fixture("property_landlord.json"))
    check_rules(home)
    assert home["listed_by"] == "landlord"
    assert home["agent"]["name"] == "Yousaf" and home["agent"]["id"] is None and home["agent"]["languages"] == []
    assert home["permits"] == [{"name": "Reference ID", "slug": "property_reference", "value": "8737-rBaEPu"}]
    assert list(home) == list(P.parse_property(fixture("property_rent.json")))
    assert list(P.parse_property({})) == list(home)


# ---- agents, agencies, projects -----------------------------------------------------

def test_agent_details():
    agent = P.parse_agent(fixture("agent.json"), {"total": 46, "checked": 3, "truchecked": 8})
    check_rules(agent)
    assert (agent["id"], agent["slug"]) == (191110, "lorana-properties-191110")
    assert agent["name"] == "Mohammed Shafraz Habeeb Mohammed" and agent["name_ar"]
    assert agent["phone"] == agent["whatsapp"] == "+971504819476"
    assert agent["email"] == "shafraz.habeeb@loranaproperties.com"
    assert agent["licences"] == [{"name": "BRN", "value": "74033"}] and agent["experience_years"] == 3
    assert agent["languages"][0] == "English" and len(agent["specialities"]) == 5
    assert agent["categories"] == ["property-for-rent/commercial", "property-for-rent/residential",
                                   "property-for-sale/residential"]
    assert (agent["listings_count"], agent["checked_listings_count"], agent["truchecked_listings_count"]) == (46, 3, 8)
    assert agent["agency"]["id"] == 300393 and agent["agency"]["name"] == "Lorana Properties"
    without = P.parse_agent(fixture("agent.json"))
    assert without["listings_count"] is None and list(without) == list(agent)
    assert list(P.parse_agent({})) == list(agent)


def test_agent_and_agency_rows():
    agent = rows("search_agents.json", P.parse_agent_row)[0]
    assert (agent["id"], agent["slug"], agent["listings_count"]) == (191110, "lorana-properties-191110", 1)
    assert agent["agency"]["id"] == 300393
    agency = rows("search_agencies.json", P.parse_agency_row)[0]
    assert (agency["id"], agency["slug"], agency["agents_count"]) == (300393, "lorana-properties-300393", 2)
    assert "DIFC" in agency["service_areas"]


def test_agency_details():
    row = answer("search_agencies.json")["hits"][0]
    agency = P.parse_agency(fixture("agency.json"), row, 54)
    check_rules(agency)
    assert (agency["id"], agency["uuid"], agency["slug"]) == (
        300393, "b3ec26b5-8d73-4b7a-89eb-4768dda2d2c8", "lorana-properties-300393")
    assert agency["licences"] == [{"name": "RERA", "value": "57500"}]
    assert "Villa" in agency["property_types"] and "DIFC" in agency["service_areas"]
    assert (agency["agents_count"], agency["listings_count"]) == (2, 54)
    assert list(P.parse_agency({})) == list(agency)


def test_project_row_and_details():
    row = rows("search_projects.json", P.parse_project_row)[0]
    assert (row["id"], row["slug"], row["name"]) == (2348, "eva-real-estate-llc/vista-del-mar", "Vista Del Mar")
    assert (row["starting_price"], row["currency"], row["handover"], row["handover_year"]) == (
        1226608, "AED", "Q4 2026", 2026)
    assert row["bedrooms"] == [1, 2, 3, 4] and row["unit_types"] == ["Apartments", "Villas"]
    project = P.parse_project(fixture("project.json"))
    check_rules(project)
    assert (project["id"], project["slug"]) == (10653, "reportage-properties-developer/reportage-hills")
    assert project["categories"] == ["property-for-sale/residential/townhouse"]
    plan = project["payment_plans"][0]
    assert plan["name"] == "Plan A" and plan["type"] == "milestones"
    assert [(s["slug"], s["percentage"]) for s in plan["steps"]] == [
        ("down_payment", 20), ("pre_handover_payment", 10), ("handover_payment", 70)]
    assert plan["steps"][1]["installments"] == [{"description": "Within 7 months from booking", "percentage": 10}]
    unit = project["units"][0]
    assert unit["name"] == "Townhouses" and unit["starting_price"] == 2590000
    assert unit["bedroom_types"][0]["bedrooms"] == 3
    assert unit["bedroom_types"][0]["layouts"][0]["name"] == "Type A"
    assert unit["bedroom_types"][0]["layouts"][0]["size_sqft"] == 2289
    assert project["amenities"] and all(isinstance(a, str) for a in project["amenities"])
    assert list(P.parse_project({})) == list(project)


# ---- sellers, businesses, reviews ---------------------------------------------------

def test_seller():
    seller = P.parse_seller(fixture("seller.json"), "0d4a8a3f-0000-4000-8000-000000000001")
    check_rules(seller)
    assert seller["id"] == "0d4a8a3f-0000-4000-8000-000000000001" and seller["name"] == "Alyase Car Rental"
    assert seller["link"] == "https://uae.dubizzle.com/public-profile/0d4a8a3f-0000-4000-8000-000000000001/"
    assert seller["joined_at"] == "2025-01-29T11:25:04Z" and seller["listings_count"] == 2
    first = seller["listings"][0]
    assert (first["id"], first["title"], first["price"], first["currency"]) == (
        100861709, "2021 Mitsubishi Attrage GLX GCC Specs", 13000, "AED")
    assert P.parse_seller({}, "x")["listings"] == []


def test_business():
    business = P.parse_business(fixture("business.json"))
    check_rules(business)
    assert (business["id"], business["name"]) == ("2c9f400a-be5f-4f3d-a861-d86fdc844e76", "Sharmax Motorcycles")
    assert business["link"] == "https://uae.dubizzle.com/business-profile/2c9f400a-be5f-4f3d-a861-d86fdc844e76/"
    assert (business["rating"], business["reviews_count"]) == (5, 5)
    assert business["address"]["neighbourhood"] == "Al Quoz Industrial Area" and business["address"]["emirate"] == "dubai"
    assert 25 < business["address"]["latitude"] < 26
    assert business["website"] and business["website"].startswith("http")
    assert all(set(row) == {"name", "link"} for row in business["social"])
    assert "website" not in [row["name"] for row in business["social"]]      # the website has its own field
    assert list(P.parse_business({})) == list(business)


def test_reviews():
    reviews = P.parse_reviews(fixture("business_reviews.json"))
    check_rules(reviews)
    assert (reviews["rating"], reviews["reviews_count"], len(reviews["reviews"])) == (5, 5, 5)
    assert reviews["next_cursor"] is None                   # five reviews fit one page
    first = reviews["reviews"][0]
    assert first["id"] == "201ddf50-b493-4099-8a0b-6e3d1ae1a345" and first["rating"] == 5
    assert first["posted_ago"] == "2 days ago"              # the site gives no date, only this text
    assert first["reviewer"]["name"] == "mahmood hassan" and first["reviewer"]["is_anonymous"] is False
    assert P.parse_reviews({}) == {"rating": None, "reviews_count": None, "reviews": [], "next_cursor": None}


def test_reviews_next_cursor_comes_from_the_next_link():
    link = ("http://uae.dubizzle.com/user-ratings/?business_uuid=0c16fcc9&cursor=cD0yMDI1LTAyLTEwKzEwJTNBNDM%3D"
            "&reviewed_as=all")
    assert P.parse_reviews({"next": link, "reviews": []})["next_cursor"] == "cD0yMDI1LTAyLTEwKzEwJTNBNDM="


# ---- locations, suggestions ---------------------------------------------------------

def test_location():
    place = rows("locations.json", P.parse_location)[0]
    assert (place["id"], place["name"], place["slug"], place["type"]) == (63, "Dubai Marina", "dubai-marina", "neighborhood")
    assert (place["city"], place["city_id"], place["parent_id"]) == ("Dubai", 2, 199)
    assert place["path"] == ["Dubai", "Dubai Marina"]
    assert 25 < place["latitude"] < 26 and 55 < place["longitude"] < 56
    assert place["listings"] == {"rent": 6895, "sale": 3812, "off_plan": 729, "new_projects": 23}


def test_suggestion():
    first = rows("suggestions.json", P.parse_suggestion)[0]
    assert first["query"] == "iphone" and first["popularity"] == 2565
    assert {"section": "classified", "listings_count": 12025} in first["sections"]


# ---- small helpers ------------------------------------------------------------------

def test_helpers():
    assert P.en({"en": " Dubai ", "ar": "دبي"}) == "Dubai" and P.en("x") == "x" and P.en(None) is None
    assert P.ar({"en": "Dubai", "ar": "دبي"}, "Dubai") == "دبي" and P.ar({"en": "A", "ar": "A"}, "A") is None
    assert P.money("158000.0") == 158000 and P.money(0) is None and P.money(None) is None
    assert P.flag("Yes") is True and P.flag("no") is False and P.flag("maybe") is None
    assert P.when(1796461366) == "2026-12-05T09:02:46Z" and P.when("1796461366") == "2026-12-05T09:02:46Z"
    assert P.when(None) is None and P.when("") is None
    assert P.plain("a<br>b &amp; c") == "a\nb & c" and P.plain("  ") is None and P.plain("two\n\nparas") == "two\n\nparas"


# ---- reference resolvers ------------------------------------------------------------

CAR_LINK = ("https://dubai.dubizzle.com/motors/used-cars/tank/500/2026/11/5/"
            "tank-500-signature-2027-gcc-specs-2-333---82a4fc0219c946e292da287a6818d9f1/")
HOME_LINK = ("https://dubai.dubizzle.com/property-for-rent/residential/apartmentflat/2026/11/17/"
             "furnished-vacant-burj-khalifa-and-zabee-2-605098/")


@pytest.mark.parametrize("value,expected", [
    ("100823333", "id:100823333"),
    (" 0100823333 ", "id:100823333"),
    ("82a4fc0219c946e292da287a6818d9f1", "uuid:82a4fc0219c946e292da287a6818d9f1"),
    ("82A4FC02-19C9-46E2-92DA-287A6818D9F1", "uuid:82a4fc0219c946e292da287a6818d9f1"),
    (CAR_LINK, "uuid:82a4fc0219c946e292da287a6818d9f1"),
    (CAR_LINK.replace("https://", "").replace("/motors", "/en/motors"), "uuid:82a4fc0219c946e292da287a6818d9f1"),
    (HOME_LINK, "link:" + HOME_LINK),
    (HOME_LINK.replace("dubizzle.com/", "dubizzle.com/ar/") + "?back=1", "link:" + HOME_LINK),
])
def test_resolve_listing(value, expected):
    assert refs.resolve_listing(value) == expected


@pytest.mark.parametrize("value,message", [
    ("", "must not be empty"),
    ("abc", "listing number, a listing uuid"),
    ("1234567890123", "at most 12 digits"),
    ("https://www.bayut.com/property/details-1.html", "not a link to www.bayut.com"),
    ("https://dubizzle.com/s/DfBu1Ht", "short link"),
    ("https://dubai.dubizzle.com/motors/used-cars/", "not a listing page"),
    ("x" * 401, "at most 400 characters"),
])
def test_resolve_listing_rejects(value, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        refs.resolve_listing(value)


def test_resolve_listings():
    assert refs.resolve_listings("100823333, 100823333 ,82a4fc0219c946e292da287a6818d9f1") == [
        "id:100823333", "uuid:82a4fc0219c946e292da287a6818d9f1"]
    with pytest.raises(ValueError, match="at least one"):
        refs.resolve_listings(" , ")
    with pytest.raises(ValueError, match=f"at most {refs.MAX_LOOKUP}"):
        refs.resolve_listings(",".join(str(n) for n in range(1, refs.MAX_LOOKUP + 2)))


@pytest.mark.parametrize("resolve,value,expected", [
    (refs.resolve_agent, "191110", "191110"),
    (refs.resolve_agent, "Lorana-Properties-191110", "lorana-properties-191110"),
    (refs.resolve_agent, "https://uae.dubizzle.com/property-agents/lorana-properties-191110/", "lorana-properties-191110"),
    (refs.resolve_agency, "https://dubai.dubizzle.com/en/property-agencies/lorana-properties-300393/?tab=agents",
     "lorana-properties-300393"),
    (refs.resolve_project, "10653", "10653"),
    (refs.resolve_project, "Reportage-Properties-Developer/Reportage-Hills/",
     "reportage-properties-developer/reportage-hills"),
    (refs.resolve_project, "https://dubai.dubizzle.com/new-projects/reportage-properties-developer/reportage-hills/",
     "reportage-properties-developer/reportage-hills"),
    (refs.resolve_seller, "AD29A2FADE45472683A59A92773AD028", "ad29a2fa-de45-4726-83a5-9a92773ad028"),
    (refs.resolve_seller, "https://uae.dubizzle.com/public-profile/ad29a2fa-de45-4726-83a5-9a92773ad028/",
     "ad29a2fa-de45-4726-83a5-9a92773ad028"),
    (refs.resolve_business, "https://uae.dubizzle.com/business-profile/2c9f400a-be5f-4f3d-a861-d86fdc844e76/",
     "2c9f400a-be5f-4f3d-a861-d86fdc844e76"),
    (refs.resolve_category, "Classified/Mobile-Phones-PDAs/", "classified/mobile-phones-pdas"),
    (refs.resolve_category, "https://dubai.dubizzle.com/motors/motorcycles/", "motors/motorcycles"),
])
def test_resolvers(resolve, value, expected):
    assert resolve(value) == expected


@pytest.mark.parametrize("resolve,value,message", [
    (refs.resolve_agent, "lorana-properties", "must be a number, a slug"),
    (refs.resolve_agent, "https://uae.dubizzle.com/property-agencies/x-1/", "not a /property-agents/ page"),
    (refs.resolve_project, "reportage-hills", "developer/project slug"),
    (refs.resolve_seller, "499326", "must be a uuid"),
    (refs.resolve_business, "https://uae.dubizzle.com/public-profile/ad29a2fa-de45-4726-83a5-9a92773ad028/",
     "not a /business-profile/ page"),
    (refs.resolve_category, "cars/used", "must start with one of"),
    (refs.resolve_category, "classified/mobile phones", "must be a category path"),
])
def test_resolvers_reject(resolve, value, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        resolve(value)


def test_property_sections_and_indexes():
    assert refs.property_section("rent", "rooms") == "property-for-rent/rooms-for-rent-flatmates"
    with pytest.raises(ValueError, match="not offered for sale; use one of: residential, commercial, land, multiple-units"):
        refs.property_section("sale", "rooms")
    assert refs.property_index("property-for-rent/residential", "newest") == "property-for-rent-residential.com"
    assert refs.property_index("property-for-sale/commercial", "price_asc") == "by_price_asc_property-for-sale-commercial.com"
    assert "apartmentflat" in refs.property_types("property-for-rent/residential")
    assert refs.dashed("82a4fc0219c946e292da287a6818d9f1") == "82a4fc02-19c9-46e2-92da-287a6818d9f1"


# ---- fixes of the smoke run (2026-12-05) -------------------------------------------------

def test_the_sites_words_for_no_value_are_null():
    assert P.text("N/A") is None and P.text(" na ") is None and P.text("-") is None
    assert P.text("Bachelors Degree") == "Bachelors Degree" and P.text("") is None
    assert P.en({"en": "N/A", "ar": "غير متاح"}) is None
    assert P.ar({"en": "Flat", "ar": "-"}, "Flat") is None
    assert P._value({"en": "N/A"}) is None and P._value("None") == "None"       # "None" is the site's own answer


def test_a_job_row_without_an_education_level_says_null():
    hit = json.loads(json.dumps(answer("search_jobs.json")["hits"][0]))
    label = next(name for name, block in hit["details"].items() if block.get("slug") == "required_education_level")
    hit["details"][label]["en"]["value"] = "N/A"
    assert P.parse_job_row(hit)["education"] is None


def test_a_property_row_names_its_neighbourhood_and_its_sms_flag():
    hit = answer("search_properties.json")["hits"][0]
    row = P.parse_property_row(hit)
    assert row["location"]["neighbourhood"] == hit["neighborhoods"]["name"]["en"][0]
    assert row["has_sms_number"] is hit["has_sms_number"]


def test_a_project_row_carries_its_point_and_its_developers_slug():
    hit = answer("search_projects.json")["hits"][0]
    row = P.parse_project_row(hit)
    assert (row["location"]["latitude"], row["location"]["longitude"]) == (hit["_geoloc"]["lat"], hit["_geoloc"]["lng"])
    assert row["developer"]["slug"] == hit["developer"]["absolute_url"]["en"].rstrip("/").rsplit("/", 1)[-1]


def test_a_rental_company_is_a_seller_type():
    hit = answer("search_rental_cars.json")["hits"][0]
    assert hit["seller_type"] == "RL" and P.parse_rental_row(hit)["seller"]["type"] == "rental_company"
