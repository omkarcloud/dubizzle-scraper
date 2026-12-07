"""Offline tests for the /dubizzle/* request schemas.

    python -m pytest dubizzle/test_schemas.py -q

Each schema: the forms it accepts (and what the endpoint function receives),
the forms it rejects, and the message a caller reads.
"""
import os
import sys

import pytest
from marshmallow import Schema

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from schema_fields import load_query  # noqa: E402
from dubizzle import refs, schemas as S, tables  # noqa: E402

CAR_UUID = "82a4fc0219c946e292da287a6818d9f1"
CAR_LINK = ("https://dubai.dubizzle.com/motors/used-cars/tank/500/2026/11/5/"
            f"tank-500-signature-2027-gcc-specs-2-333---{CAR_UUID}/")
HOME_LINK = ("https://dubai.dubizzle.com/property-for-rent/residential/apartmentflat/2026/11/17/"
             "furnished-vacant-burj-khalifa-and-zabee-2-605098/")
BUSINESS = "2c9f400a-be5f-4f3d-a861-d86fdc844e76"
SELLER = "ad29a2fa-de45-4726-83a5-9a92773ad028"

ALL_SCHEMAS = [value for value in vars(S).values()
               if isinstance(value, type) and issubclass(value, Schema) and value.__module__ == S.__name__
               and value is not S.BaseSchema]


def ok(schema, query):
    data, error = load_query(schema, query)
    assert error is None, error
    return data


def bad(schema, query, field, message):
    data, error = load_query(schema, query)
    assert data is None, data
    assert field in error["errors"], error
    assert message in " ".join(error["errors"][field]), error["errors"][field]
    assert error["error"].startswith("Invalid parameters: ")
    return error


# ---- every schema -------------------------------------------------------------------

def test_every_schema_is_covered_here():
    assert len(ALL_SCHEMAS) == 22


@pytest.mark.parametrize("schema", ALL_SCHEMAS, ids=lambda s: s.__name__)
def test_every_field_has_a_one_line_description(schema):
    for name, field in schema().fields.items():
        text = field.metadata.get("description")
        assert text and "\n" not in text and len(text) <= 260, (schema.__name__, name, text)


@pytest.mark.parametrize("schema", ALL_SCHEMAS, ids=lambda s: s.__name__)
def test_an_unknown_param_is_rejected(schema):
    _, error = load_query(schema, {"colour": "red"})
    assert "colour" in error["errors"] and "Unknown field" in error["error"]


@pytest.mark.parametrize("schema", [S.CarsSearchSchema, S.RentalCarsSearchSchema, S.PropertiesSearchSchema,
                                    S.ClassifiedsSearchSchema, S.JobsSearchSchema, S.ListingsSearchSchema,
                                    S.AgentsSearchSchema, S.AgenciesSearchSchema, S.ProjectsSearchSchema],
                         ids=lambda s: s.__name__)
def test_every_search_works_with_no_param_and_pages_from_1(schema):
    data = ok(schema, {})
    assert data["page"] == 1
    assert all(value is None for key, value in data.items() if key not in ("page", "sort", "purpose", "category"))
    bad(schema, {"page": "0"}, "page", "greater than or equal to 1")
    bad(schema, {"page": "two"}, "page", "Not a valid integer")


# ---- cars ---------------------------------------------------------------------------

def test_cars_search_maps_the_site_values():
    data = ok(S.CarsSearchSchema, {
        "query": "  land   cruiser ", "make": "Toyota", "model": "Land-Cruiser", "city": "Abu-Dhabi", "location_id": "92",
        "min_price": "50000", "max_price": "60000.5", "min_year": "2020", "max_year": "2024", "max_kilometers": "10000",
        "seller_type": "dealer", "body_type": "SUV", "fuel_type": "electric", "transmission": "automatic",
        "regional_specs": "gcc", "is_new": "true", "inspected": "1", "has_video": "yes", "has_360_view": "true",
        "export_only": "true", "first_owner": "true", "dealer_id": "2192", "posted_after": "2026-12-01",
        "sort": "Price_Asc", "page": "3"})
    assert data["query"] == "land cruiser" and (data["make"], data["model"]) == ("toyota", "land-cruiser")
    assert data["city"] == 3 and data["location_id"] == 92
    assert (data["min_price"], data["max_price"]) == (50000.0, 60000.5)
    assert (data["seller_type"], data["body_type"], data["fuel_type"], data["transmission"], data["regional_specs"]) == (
        "DL", 352, 383, 377, 824)
    assert all(data[flag] is True for flag in ("is_new", "inspected", "has_video", "has_360_view", "export_only",
                                               "first_owner"))
    assert (data["posted_after"], data["sort"], data["page"]) == ("2026-12-01", "price_asc", 3)
    assert ok(S.CarsSearchSchema, {})["sort"] == "popular"


@pytest.mark.parametrize("query,field,message", [
    ({"model": "land-cruiser"}, "model", "Needs make"),
    ({"make": "land rover"}, "make", "letters, digits and dashes"),
    ({"city": "london"}, "city", "Must be one of: dubai, abu-dhabi"),
    ({"body_type": "tank"}, "body_type", "Must be one of: suv, coupe"),
    ({"sort": "cheapest"}, "sort", "Must be one of: popular, newest"),
    ({"is_new": "false"}, "is_new", "Must be true, or not provided"),
    ({"min_price": "9", "max_price": "3"}, "min_price", "Must not be above max_price"),
    ({"min_year": "2025", "max_year": "2020"}, "min_year", "Must not be above max_year"),
    ({"min_price": "-1"}, "min_price", "greater than or equal to 0"),
    ({"min_year": "1700"}, "min_year", "greater than or equal to 1900"),
    ({"posted_after": "01/12/2026"}, "posted_after", "YYYY-MM-DD"),
    ({"posted_after": "2999-01-01"}, "posted_after", "today or a past date"),
    ({"page": str(S.CAR_PAGES + 1)}, "page", f"less than or equal to {S.CAR_PAGES}"),
    ({"location_id": "marina"}, "location_id", "Not a valid integer"),
])
def test_cars_search_rejects(query, field, message):
    bad(S.CarsSearchSchema, query, field, message)


def test_rental_cars_search():
    data = ok(S.RentalCarsSearchSchema, {"make": "toyota", "city": "dubai", "max_daily_price": "150", "body_type": "suv",
                                         "sort": "daily_price_asc"})
    assert (data["make"], data["city"], data["max_daily_price"], data["sort"]) == ("toyota", 2, 150.0, "daily_price_asc")
    assert data["body_type"] == tables.RENTAL_BODY_TYPES["suv"] != tables.CAR_BODY_TYPES["suv"]
    bad(S.RentalCarsSearchSchema, {"sort": "price_asc"}, "sort", "daily_price_asc")
    bad(S.RentalCarsSearchSchema, {"min_daily_price": "200", "max_daily_price": "100"}, "min_daily_price", "Must not be above")


# ---- one `id` per details endpoint --------------------------------------------------

@pytest.mark.parametrize("value,expected", [
    ("100823333", "id:100823333"),
    (CAR_UUID, "uuid:" + CAR_UUID),
    ("82A4FC02-19C9-46E2-92DA-287A6818D9F1", "uuid:" + CAR_UUID),
    (CAR_LINK, "uuid:" + CAR_UUID),
])
def test_listing_id_takes_a_number_a_uuid_or_a_link(value, expected):
    assert ok(S.ListingDetailsSchema, {"id": value}) == {"id": expected}


@pytest.mark.parametrize("value,message", [
    ("", "Must not be empty"),
    ("tank-500", "listing number, a listing uuid (32 hex digits) or a dubizzle.com link"),
    (HOME_LINK, "This is a property link: ask /dubizzle/properties/details."),
    ("https://www.bayut.com/property/details-1.html", "not a link to www.bayut.com"),
    ("https://dubizzle.com/s/DfBu1Ht", "short link"),
])
def test_listing_id_rejects(value, message):
    bad(S.ListingDetailsSchema, {"id": value}, "id", message)


def test_listing_id_is_required_and_the_only_param():
    bad(S.ListingDetailsSchema, {}, "id", "Missing data for required field")
    _, error = load_query(S.ListingDetailsSchema, {"id": "100823333", "url": CAR_LINK})
    assert "url" in error["errors"]                         # no sibling `url` param: the link goes in `id`


def test_property_id_keeps_a_property_link():
    assert ok(S.PropertyDetailsSchema, {"id": HOME_LINK}) == {"id": "link:" + HOME_LINK}
    assert ok(S.PropertyDetailsSchema, {"id": "28226981"}) == {"id": "id:28226981"}
    assert ok(S.PropertyDetailsSchema, {"id": "b6956227-6161-4bab-8a2c-6dba025b9516"}) == {
        "id": "uuid:b695622761614bab8a2c6dba025b9516"}
    bad(S.PropertyDetailsSchema, {"id": "https://dubai.dubizzle.com/property-for-rent/residential/"}, "id",
        "not a listing page")


@pytest.mark.parametrize("schema,value,expected", [
    (S.AgentSchema, "191110", "191110"),
    (S.AgentSchema, "https://uae.dubizzle.com/property-agents/lorana-properties-191110/", "lorana-properties-191110"),
    (S.AgencySchema, "lorana-properties-300393", "lorana-properties-300393"),
    (S.ProjectSchema, "10653", "10653"),
    (S.ProjectSchema, "https://dubai.dubizzle.com/new-projects/reportage-properties-developer/reportage-hills/",
     "reportage-properties-developer/reportage-hills"),
    (S.BusinessSchema, "https://uae.dubizzle.com/business-profile/" + BUSINESS + "/", BUSINESS),
    (S.BusinessSchema, BUSINESS.replace("-", "").upper(), BUSINESS),
])
def test_profile_ids(schema, value, expected):
    assert ok(schema, {"id": value})["id"] == expected


@pytest.mark.parametrize("schema,value,message", [
    (S.AgentSchema, "lorana-properties", "must be a number, a slug such as lorana-properties-191110"),
    (S.AgencySchema, "https://uae.dubizzle.com/property-agents/x-1/", "not a /property-agencies/ page"),
    (S.ProjectSchema, "reportage-hills", "developer/project slug"),
    (S.SellerSchema, "499326", "must be a uuid (32 hex digits) or a dubizzle.com /public-profile/ link"),
    (S.BusinessSchema, "sharmax", "must be a uuid"),
])
def test_profile_ids_reject(schema, value, message):
    bad(schema, {"id": value}, "id", message)


def test_listing_pages_of_an_agent_an_agency_and_a_seller():
    assert ok(S.AgentListingsSchema, {"id": "191110", "page": "2"}) == {"id": "191110", "page": 2}
    assert ok(S.AgencyListingsSchema, {"id": "300393"}) == {"id": "300393", "page": 1}
    assert ok(S.SellerSchema, {"id": SELLER}) == {"id": SELLER, "page": 1}
    bad(S.AgentListingsSchema, {"id": "191110", "page": "9999"}, "page", f"less than or equal to {S.LISTING_PAGES}")


def test_business_reviews_cursor():
    assert ok(S.BusinessReviewsSchema, {"id": BUSINESS}) == {"id": BUSINESS, "cursor": None}
    assert ok(S.BusinessReviewsSchema, {"id": BUSINESS, "cursor": "cD0yMDI1LTAyLTEw"})["cursor"] == "cD0yMDI1LTAyLTEw"
    bad(S.BusinessReviewsSchema, {"id": BUSINESS, "cursor": "x" * 301}, "cursor", "Longer than maximum length 300")


# ---- properties ---------------------------------------------------------------------

def test_properties_search_defaults_to_homes_for_rent():
    data = ok(S.PropertiesSearchSchema, {})
    assert (data["purpose"], data["category"], data["sort"], data["page"]) == ("rent", "residential", "popular", 1)


def test_properties_search_maps_the_site_values():
    data = ok(S.PropertiesSearchSchema, {
        "purpose": "Sale", "category": "residential", "property_type": "Villahouse", "city": "dubai", "location_id": "59",
        "bedrooms": "studio, 1,2,2", "bathrooms": "3", "furnished": "false", "min_size": "500", "listed_by": "landlord",
        "amenities": "Balcony, private-pool", "completion_status": "off-plan", "has_tour": "true", "sort": "price_desc"})
    assert (data["purpose"], data["property_type"], data["city"]) == ("sale", "villahouse", 2)
    assert data["bedrooms"] == [0, 1, 2] and data["bathrooms"] == [3]
    assert data["furnished"] is False and data["listed_by"] == "LA"
    assert data["amenities"] == ["balcony", "private-pool"] and data["completion_status"] == "off_plan"
    assert ok(S.PropertiesSearchSchema, {"rent_period": "monthly"})["rent_period"] == "mo"


@pytest.mark.parametrize("query,field,message", [
    ({"purpose": "lease"}, "purpose", "Must be one of: rent, sale"),
    ({"purpose": "sale", "category": "rooms"}, "category",
     "not offered for sale; use one of: residential, commercial, land, multiple-units"),
    ({"property_type": "villa"}, "property_type", "Must be one of: apartmentflat"),
    ({"purpose": "sale", "property_type": "apartmentflat"}, "property_type", "the types of property-for-sale/residential"),
    ({"purpose": "sale", "rent_period": "monthly"}, "rent_period", "Only with purpose=rent"),
    ({"completion_status": "ready"}, "completion_status", "Only with purpose=sale"),
    ({"amenities": "helipad"}, "amenities", "'helipad' is not one of: maids-room"),
    ({"bedrooms": "two"}, "bedrooms", "whole numbers from 0 to 20"),
    ({"bedrooms": "99"}, "bedrooms", "whole numbers from 0 to 20"),
    ({"furnished": "maybe"}, "furnished", "Must be true or false"),
    ({"min_size": "900", "max_size": "100"}, "min_size", "Must not be above max_size"),
    ({"page": str(S.PROPERTY_PAGES + 1)}, "page", f"less than or equal to {S.PROPERTY_PAGES}"),
])
def test_properties_search_rejects(query, field, message):
    bad(S.PropertiesSearchSchema, query, field, message)


def test_every_property_category_has_types_or_none():
    for (purpose, category), section in refs.PROPERTY_SECTIONS.items():
        data = ok(S.PropertiesSearchSchema, {"purpose": purpose, "category": category})
        assert (data["purpose"], data["category"]) == (purpose, category)
        for kind in refs.property_types(section)[:2]:
            assert ok(S.PropertiesSearchSchema, {"purpose": purpose, "category": category,
                                                 "property_type": kind})["property_type"] == kind


# ---- classifieds, jobs, any listing -------------------------------------------------

def test_classifieds_search():
    data = ok(S.ClassifiedsSearchSchema, {"query": "sofa", "category": "Classified/Furniture-Home-Garden/",
                                          "brand_new": "true", "verified_seller": "true", "sort": "newest"})
    assert data["category"] == "classified/furniture-home-garden" and data["brand_new"] is True
    link = "https://dubai.dubizzle.com/classified/mobile-phones-pdas/mobile-phones/"
    assert ok(S.ClassifiedsSearchSchema, {"category": link})["category"] == "classified/mobile-phones-pdas/mobile-phones"
    bad(S.ClassifiedsSearchSchema, {"category": "jobs/accounting-finance"}, "category", "Must start with classified/")
    bad(S.ClassifiedsSearchSchema, {"category": "phones"}, "category", "must start with one of")
    bad(S.ClassifiedsSearchSchema, {"query": "x" * 201}, "query", "Longer than maximum length 200")
    bad(S.ClassifiedsSearchSchema, {"page": "51"}, "page", "less than or equal to 50")


def test_jobs_search_maps_the_site_values():
    data = ok(S.JobsSearchSchema, {"category": "jobs/accounting-finance", "employment_type": "part-time",
                                   "experience": "0-1-years", "education": "masters", "salary_range": "negotiable",
                                   "remote": "true", "sort": "newest"})
    # 0 is a real value of three of these filters, so it must survive as 0 and not as "no filter"
    assert (data["employment_type"], data["experience"], data["education"], data["salary_range"]) == ("PT", 0, 3, 0)
    assert data["remote"] is True
    bad(S.JobsSearchSchema, {"sort": "oldest"}, "sort", "Must be one of: popular, newest")
    bad(S.JobsSearchSchema, {"experience": "3-years"}, "experience", "0-1-years, 1-2-years")
    bad(S.JobsSearchSchema, {"category": "classified/pets"}, "category", "Must start with jobs/")
    bad(S.JobsSearchSchema, {"page": "21"}, "page", "less than or equal to 20")


def test_listings_search_takes_any_category_and_a_business():
    data = ok(S.ListingsSearchSchema, {"query": "iphone", "category": "motors/motorcycles", "city": "sharjah",
                                       "business_id": "https://uae.dubizzle.com/business-profile/" + BUSINESS + "/",
                                       "sort": "price_asc"})
    assert (data["category"], data["city"], data["business_id"], data["sort"]) == ("motors/motorcycles", 12, BUSINESS,
                                                                                   "price_asc")
    assert ok(S.ListingsSearchSchema, {})["sort"] == "relevance"
    assert ok(S.ListingsSearchSchema, {"category": "community"})["category"] == "community"
    bad(S.ListingsSearchSchema, {"business_id": "sharmax"}, "business_id", "must be a uuid")
    bad(S.ListingsSearchSchema, {"sort": "price_desc"}, "sort", "Must be one of: relevance, newest, price_asc")


def test_listings_lookup():
    data = ok(S.ListingsLookupSchema, {"ids": f"100823333, {CAR_UUID},100823333,{CAR_LINK}"})
    assert data == {"ids": ["id:100823333", "uuid:" + CAR_UUID]}
    bad(S.ListingsLookupSchema, {}, "ids", "Missing data for required field")
    bad(S.ListingsLookupSchema, {"ids": " , "}, "ids", "at least one listing number, uuid or link")
    bad(S.ListingsLookupSchema, {"ids": "100823333," + HOME_LINK}, "ids", "A property link cannot be looked up")
    bad(S.ListingsLookupSchema, {"ids": ",".join(str(n) for n in range(1, refs.MAX_LOOKUP + 2))}, "ids",
        f"at most {refs.MAX_LOOKUP} values")


def test_suggestions_and_locations():
    assert ok(S.SearchSuggestionsSchema, {"query": " iph "}) == {"query": "iph", "section": "all"}
    assert ok(S.SearchSuggestionsSchema, {"query": "toy", "section": "Motors"})["section"] == "motors"
    bad(S.SearchSuggestionsSchema, {}, "query", "Missing data for required field")
    bad(S.SearchSuggestionsSchema, {"query": "  "}, "query", "Must not be empty")
    bad(S.SearchSuggestionsSchema, {"query": "x", "section": "property"}, "section", "Must be one of: all, motors, classifieds, jobs")
    assert ok(S.LocationsAutocompleteSchema, {"query": "marina", "city": "abu-dhabi"}) == {"query": "marina", "city": 3}
    bad(S.LocationsAutocompleteSchema, {"query": "x" * 101}, "query", "Length must be between 1 and 100")


# ---- agents, agencies, projects -----------------------------------------------------

def test_agents_search():
    data = ok(S.AgentsSearchSchema, {"query": "mohammed", "purpose": "sale", "city": "dubai", "location_id": "63",
                                     "language": "russian", "agency_id": "300393"})
    assert (data["purpose"], data["city"], data["location_id"], data["language"], data["agency_id"]) == (
        "sale", 2, 63, "Russian", 300393)
    assert ok(S.AgentsSearchSchema, {})["purpose"] == "rent"
    bad(S.AgentsSearchSchema, {"purpose": "lease"}, "purpose", "Must be one of: rent, sale")
    bad(S.AgentsSearchSchema, {"agency_id": "0"}, "agency_id", "greater than or equal to 1")
    bad(S.AgentsSearchSchema, {"page": "21"}, "page", "less than or equal to 20")


def test_projects_search():
    data = ok(S.ProjectsSearchSchema, {"city": "dubai", "developer": " Emaar ", "handover_year": "2027", "bedrooms": "0",
                                       "sort": "downpayment_asc"})
    assert (data["city"], data["developer"], data["handover_year"], data["bedrooms"], data["sort"]) == (
        2, "Emaar", 2027, 0, "downpayment_asc")
    bad(S.ProjectsSearchSchema, {"handover_year": "27"}, "handover_year", "greater than or equal to 2000")
    bad(S.ProjectsSearchSchema, {"bedrooms": "-1"}, "bedrooms", "greater than or equal to 0")
    bad(S.ProjectsSearchSchema, {"sort": "cheapest"}, "sort", "Must be one of: popular, newest, handover")


# ---- empty params (a form or an automation that sends every field) -------------------

from marshmallow import Schema as _Schema  # noqa: E402
from schema_fields import load_query as _load_query  # noqa: E402

_REQUIRED = {"id": "123456", "ids": "123456,234567", "query": "marina"}
# what a schema needs besides the values above before it loads at all
_ALSO = {"BusinessSchema": {"id": "0123456789abcdef0123456789abcdef"},
         "BusinessReviewsSchema": {"id": "0123456789abcdef0123456789abcdef"},
         "SellerSchema": {"id": "0123456789abcdef0123456789abcdef"}}
_EVERY_SCHEMA = [value for value in vars(S).values()
                 if isinstance(value, type) and issubclass(value, _Schema) and value.__module__ == S.__name__
                 and value is not S.BaseSchema and not value.__name__.startswith("_")]


@pytest.mark.parametrize("schema", _EVERY_SCHEMA, ids=lambda s: s.__name__)
def test_an_empty_optional_param_is_the_absent_param(schema):
    # `page=` was refused as not a valid integer, `sort=` lost its default, a text with a length check was a 500
    fields = {field.data_key or name: field for name, field in schema().fields.items()}
    also = _ALSO.get(schema.__name__, {})
    base = {**{key: _REQUIRED[key] for key, field in fields.items() if field.required}, **also}
    expected, error = _load_query(schema, base)
    assert error is None, error
    for key, field in fields.items():
        for empty in ("", "  "):
            data, error = _load_query(schema, dict(base, **{key: empty}))
            if field.required:
                assert data is None and key in error["errors"], key
            elif key not in also:
                assert error is None and data == expected, key
    everything = {key: "" for key in fields if key not in base}
    assert _load_query(schema, dict(base, **everything)) == (expected, None)
