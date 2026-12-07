"""Offline tests for dubizzle/api.py: the filter each search sends, the
existence checks that turn an empty answer into a 404, the lookup (numbers
and uuids in two requests), a number -> its listing, the car seller's phone,
and the profile endpoints. The fetch functions are replaced by ones that
answer the fixtures and record how they were asked; the cache is off.

    python -m pytest dubizzle/test_api.py -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from schema_fields import load_query  # noqa: E402
from dubizzle import api, refs, schemas  # noqa: E402
from dubizzle.fetch import (DubizzleBadRequest, DubizzleBlocked, DubizzleNotFound, DubizzleSignInOnly,  # noqa: E402
                            DubizzleUpstreamError)

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
CAR_ID, CAR_UUID = 100823333, "82a4fc0219c946e292da287a6818d9f1"
BUSINESS = "2c9f400a-be5f-4f3d-a861-d86fdc844e76"


def load(name):
    with open(os.path.join(FX, name), encoding="utf-8") as f:
        return json.load(f)


def result(name):
    """The one result of a saved search answer."""
    return load(name)["results"][0]


def query(schema, **params):
    data, error = load_query(schema, {k: str(v) for k, v in params.items()})
    assert error is None, error
    return data


EMPTY = {"hits": [], "nbHits": 0, "nbPages": 0, "page": 0, "hitsPerPage": 50}


class Search:
    """Stands in for the search service: `answer(request) -> result`, and every request is kept."""

    def __init__(self, monkeypatch, answer):
        self.answer, self.requests, self.calls = answer, [], 0
        monkeypatch.setattr(api.fetch, "search", self.search)
        monkeypatch.setattr(api.fetch, "search_one", lambda request, label="search": self.search([request], label)[0])

    def search(self, requests, label="search"):
        self.calls += 1
        self.requests.extend(requests)
        return [self.answer(request) for request in requests]

    def filters(self, n=0):
        return self.requests[n]["filters"].split(" AND ")


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    monkeypatch.setattr(config, "CACHE_ENABLED", False)
    monkeypatch.setattr(config, "DUBIZZLE_SELLER_PHONES", True)


def always(answer):
    return lambda request: answer


def empty_unless_exists(*existing):
    """Every page is empty; an existence check (0 rows asked) says yes for the clauses in `existing`."""
    def answer(request):
        if request["hitsPerPage"] == 0:
            return {"hits": [], "nbHits": 1 if request["filters"] in existing else 0}
        return EMPTY
    return answer


# ---- what a search sends -----------------------------------------------------------

def test_request_shape():
    request = api._request("motors.com", ['("a":"b")', None, False, "(c=1)"], "tank", page=3)
    assert request == {"indexName": "motors.com", "query": "tank", "filters": '("a":"b") AND (c=1)', "page": 2,
                       "hitsPerPage": 50, "attributesToHighlight": [], "attributesToSnippet": []}
    assert api._request("x")["query"] == "" and api._request("x")["filters"] == ""


def test_filter_writers():
    assert api._is("site.id", "2") == '("site.id":"2")'
    assert api._is("developer.name.en", 'Al "Habtoor"') == '("developer.name.en":"Al \\"Habtoor\\"")'
    assert api._eq("tags", 352) == "(tags=352)"
    assert api._cmp("price", ">=", 50000.0) == "(price>=50000)" and api._cmp("price", "<=", 99.5) == "(price<=99.5)"
    assert api._cmp("price", ">=", None) is None
    assert api._any("bedrooms", [1, 2]) == "(bedrooms=1 OR bedrooms=2)" and api._any("bedrooms", None) is None
    assert api._epoch("2026-12-01") == 1796083200


def test_cars_search_filters(monkeypatch):
    search = Search(monkeypatch, always(result("search_cars.json")))
    out = api._cars_search(**query(
        schemas.CarsSearchSchema, query="vxr", make="toyota", model="land-cruiser", city="dubai", location_id=63,
        min_price=50000, max_year=2024, max_kilometers=90000, seller_type="dealer", body_type="suv", fuel_type="petrol",
        transmission="automatic", regional_specs="gcc", is_new="true", inspected="true", has_video="true",
        has_360_view="true", export_only="true", first_owner="true", dealer_id=2192, posted_after="2026-12-01",
        sort="price_asc", page=2))
    request = search.requests[0]
    assert request["indexName"] == "by_price_asc_motors.com" and request["query"] == "vxr" and request["page"] == 1
    assert search.filters() == [
        '("category_v2.slug_paths":"motors/used-cars/toyota/land-cruiser")', '("site.id":"2")', "(places.id=63)",
        "(price>=50000)", "(year<=2024)", "(kilometers<=90000)", '("seller_type":"DL")',
        "(tags=352)", "(tags=380)", "(tags=377)", "(tags=824)", "(car_condition:new)",
        "(is_inspected_by_dubizzle:true)", "(has_video_url:true)", "(has_view360:true)", "(is_export_car:true)",
        '("details.Badges.en.value":"First Owner")', "(auto_agent_id=2192)", "(added>=1796083200)"]
    assert list(out) == ["cars", "pagination"] and out["cars"] and out["pagination"]["page"] == 2
    assert search.calls == 1                                # rows came back: no existence check is asked


def test_cars_search_with_nothing_set_asks_the_whole_section(monkeypatch):
    search = Search(monkeypatch, always(result("search_cars.json")))
    out = api._cars_search(**query(schemas.CarsSearchSchema))
    assert search.requests[0]["indexName"] == "by_products_desc_motors.com"
    assert search.filters() == ['("category_v2.slug_paths":"motors/used-cars")']
    assert out["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": out["pagination"]["total_pages"],
                                 "total_count": out["pagination"]["total_count"]}
    assert out["pagination"]["total_count"] > 0


@pytest.mark.parametrize("params,existing,message", [
    ({"make": "toyotaa"}, (), "no car make 'toyotaa'"),
    ({"make": "toyota", "model": "nope"}, ('type:make AND make.slug:"toyota"',), "no toyota model 'nope'"),
    ({"location_id": 999999}, (), "no location with the id 999999"),
    ({"make": "toyota", "dealer_id": 5}, ('type:make AND make.slug:"toyota"',), "no car dealer with the id 5"),
])
def test_cars_search_names_what_does_not_exist(monkeypatch, params, existing, message):
    Search(monkeypatch, empty_unless_exists(*existing))
    with pytest.raises(DubizzleNotFound, match=message):
        api._cars_search(**query(schemas.CarsSearchSchema, **params))


def test_a_search_that_matches_nothing_real_is_an_empty_page(monkeypatch):
    search = Search(monkeypatch, empty_unless_exists('type:make AND make.slug:"toyota"', "id=63"))
    out = api._cars_search(**query(schemas.CarsSearchSchema, make="toyota", location_id=63, min_price=99999999))
    assert out == {"cars": [], "pagination": {"page": 1, "items_per_page": 50, "total_pages": 0, "total_count": 0}}
    checks = search.requests[1:]
    assert [(r["indexName"], r["hitsPerPage"]) for r in checks] == [(refs.CAR_NAMES_INDEX, 0), (refs.LOCATIONS_INDEX, 0)]


def test_rental_cars_search(monkeypatch):
    search = Search(monkeypatch, always(result("search_rental_cars.json")))
    out = api._rental_cars_search(**query(schemas.RentalCarsSearchSchema, make="toyota", city="dubai",
                                          min_daily_price=100, body_type="suv"))
    assert search.requests[0]["indexName"] == refs.RENTAL_SORTS["popular"]
    assert search.filters() == ['("category_v2.slug_paths":"motors/rental-cars/toyota")', '("site.id":"2")',
                                "(daily_rental_price>=100)", "(tags=17659)"]
    assert out["rental_cars"] and "daily_price" in json.dumps(out["rental_cars"][0])
    Search(monkeypatch, empty_unless_exists())
    with pytest.raises(DubizzleNotFound, match="no rental cars of the make 'zzz'"):
        api._rental_cars_search(**query(schemas.RentalCarsSearchSchema, make="zzz"))


def test_properties_search_filters(monkeypatch):
    search = Search(monkeypatch, always(result("search_properties.json")))
    out = api._properties_search(**query(
        schemas.PropertiesSearchSchema, purpose="sale", property_type="villahouse", city="dubai", location_id=59,
        min_price=1000000, bedrooms="1,2", bathrooms="2", furnished="true", min_size=800, listed_by="landlord",
        amenities="balcony", completion_status="off-plan", has_video="true", has_tour="true", sort="newest"))
    assert search.requests[0]["indexName"] == refs.property_index("property-for-sale/residential", "newest")
    filters = search.filters()
    # a place id is an area's or a building's; a row keeps the two apart (its building is not among its areas)
    assert filters[:3] == ['("categories_v2.slug_paths":"property-for-sale/residential/villahouse")', '("city.id"=2)',
                           '("neighborhoods.ids"=59 OR "building.id"=59)']
    assert "(price>=1000000)" in filters and "(bedrooms=1 OR bedrooms=2)" in filters and "(bathrooms=2)" in filters
    assert '("furnished":"true")' in filters and "(size>=800)" in filters and '("listed_by.value":"LA")' in filters
    assert '("completion_status":"off_plan")' in filters
    assert "(has_video_url:true)" in filters and "(has_tour_url:true)" in filters
    assert filters[-1] == f"(amenities_v2.id={refs.amenity_ids('sale')['balcony']})"
    assert out["properties"] and list(out) == ["properties", "pagination"]


def test_properties_search_defaults_and_rent_filters(monkeypatch):
    search = Search(monkeypatch, always(result("search_properties.json")))
    api._properties_search(**query(schemas.PropertiesSearchSchema, rent_period="monthly", furnished="false"))
    assert search.filters() == ['("categories_v2.slug_paths":"property-for-rent/residential")', '("furnished":"false")',
                                '("rent_is_paid.short_name.en":"mo")']
    Search(monkeypatch, empty_unless_exists())
    with pytest.raises(DubizzleNotFound, match="no location with the id 5"):
        api._properties_search(**query(schemas.PropertiesSearchSchema, location_id=5))


def test_a_developers_listings_are_asked_by_their_flag(monkeypatch):
    search = Search(monkeypatch, always(result("search_properties.json")))
    api._properties_search(**query(schemas.PropertiesSearchSchema, purpose="sale", listed_by="developer"))
    assert search.filters() == ['("categories_v2.slug_paths":"property-for-sale/residential")', "(is_developer_listing:true)"]


def test_classifieds_search(monkeypatch):
    search = Search(monkeypatch, always(result("search_classifieds.json")))
    category = "classified/mobile-phones-pdas/mobile-phones"
    out = api._classifieds_search(**query(schemas.ClassifiedsSearchSchema, category=category, city="dubai",
                                          max_price=900, brand_new="true", verified_seller="true"))
    assert search.filters() == [f'("category_v2.slug_paths":"{category}")', '("site.id":"2")', "(price<=900)",
                                '("tag_slugs_v2.age":"brand-new")', "(is_verified_user:true)"]
    assert out["classifieds"]
    search = Search(monkeypatch, always(result("search_classifieds.json")))
    api._classifieds_search(**query(schemas.ClassifiedsSearchSchema))
    assert search.filters() == ['("category_v2.slug_paths":"classified")']
    Search(monkeypatch, empty_unless_exists())
    with pytest.raises(DubizzleNotFound, match="no category 'classified/nope'"):
        api._classifieds_search(**query(schemas.ClassifiedsSearchSchema, category="classified/nope"))


def test_jobs_search(monkeypatch):
    search = Search(monkeypatch, always(result("search_jobs.json")))
    data = query(schemas.JobsSearchSchema, city="dubai", employment_type="part-time", experience="2-5-years",
                 salary_range="4000-5999", remote="true")
    out = api._jobs_search(**data)
    assert search.filters() == [
        '("category_v2.slug_paths":"jobs")', '("site.id":"2")', f'("required_commitment":"{data["employment_type"]}")',
        f"(required_work_experience={data['experience']})", f"(salary={data['salary_range']})",
        '("details.Remote Job.en.value":"Yes")']
    assert out["jobs"]


def test_jobs_search_keeps_a_filter_whose_value_is_zero(monkeypatch):
    search = Search(monkeypatch, always(result("search_jobs.json")))
    api._jobs_search(query=None, category=None, city=None, employment_type=None, experience=0, education=0,
                     salary_range=0, remote=None, sort="newest", page=1)
    assert search.filters()[1:] == ["(required_work_experience=0)", "(required_education_level=0)", "(salary=0)"]


def test_listings_search(monkeypatch):
    search = Search(monkeypatch, always(result("search_listings.json")))
    out = api._listings_search(**query(schemas.ListingsSearchSchema, query="iphone", business_id=BUSINESS))
    assert search.requests[0]["indexName"] == refs.LISTING_SORTS["relevance"] and search.requests[0]["query"] == "iphone"
    assert search.filters() == [f'("business.id":"{BUSINESS}")']
    assert out["listings"] and {"kind", "category", "location"} <= set(out["listings"][0])
    Search(monkeypatch, empty_unless_exists())
    with pytest.raises(DubizzleNotFound, match=f"no business with the id {BUSINESS}"):
        api._listings_search(**query(schemas.ListingsSearchSchema, business_id=BUSINESS))


def test_a_page_past_the_end_is_an_empty_page(monkeypatch):
    past = {"hits": [], "nbHits": 2538, "nbPages": 51, "page": 199, "hitsPerPage": 50}
    search = Search(monkeypatch, always(past))
    out = api._rental_cars_search(**query(schemas.RentalCarsSearchSchema, page=200))
    assert out == {"rental_cars": [], "pagination": {"page": 200, "items_per_page": 50, "total_pages": 51,
                                                     "total_count": 2538}}
    assert search.calls == 1


# ---- listings/lookup ---------------------------------------------------------------

def test_lookup_sends_numbers_and_uuids_as_two_requests_of_one_call(monkeypatch):
    car, home = result("lookup_car.json"), result("lookup_property.json")
    search = Search(monkeypatch, lambda request: car if request["filters"].startswith("id=") else home)
    home_uuid = home["hits"][0]["uuid"].replace("-", "")
    out = api._listings_lookup(**query(schemas.ListingsLookupSchema, ids=f"{CAR_ID},{home_uuid},999"))
    assert search.calls == 1 and len(search.requests) == 2
    assert search.requests[0]["filters"] == f"id={CAR_ID} OR id=999"
    assert search.requests[1]["filters"] == f'uuid:{home_uuid} OR uuid:"{refs.dashed(home_uuid)}"'
    assert {r["hitsPerPage"] for r in search.requests} == {api.LOOKUP_ROWS}
    assert out["count"] == 2 and out["not_found"] == ["999"]
    assert [row["kind"] for row in out["listings"]] == ["car", "property"]


def test_lookup_of_one_kind_sends_one_request_and_lists_a_row_once(monkeypatch):
    car = result("lookup_car.json")
    search = Search(monkeypatch, always({**car, "hits": car["hits"] * 2}))
    out = api._listings_lookup(ids=[f"id:{CAR_ID}"])
    assert len(search.requests) == 1 and out["count"] == 1 and out["not_found"] == []


def test_lookup_of_nothing_found(monkeypatch):
    Search(monkeypatch, always(result("lookup_not_found.json")))
    assert api._listings_lookup(ids=["id:1", f"uuid:{CAR_UUID}"]) == {"count": 0, "listings": [],
                                                                    "not_found": ["1", CAR_UUID]}


# ---- a number -> its listing, and the details of a listing -------------------------

class Listing:
    """Stands in for the two listing calls of fetch."""

    def __init__(self, monkeypatch, payload=None, profile=None):
        self.payload, self.profile, self.asked, self.profiles = payload, profile, [], []
        monkeypatch.setattr(api.fetch, "fetch_listing", self.fetch_listing)
        monkeypatch.setattr(api.fetch, "fetch_listing_profile", self.fetch_profile)

    def fetch_listing(self, section, uuid, link=None):
        self.asked.append((section, uuid, link))
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload

    def fetch_profile(self, category_id, uuid):
        self.profiles.append((category_id, uuid))
        if isinstance(self.profile, Exception):
            raise self.profile
        return self.profile


def test_a_number_is_resolved_to_the_uuid_and_link_the_listing_call_needs(monkeypatch):
    Search(monkeypatch, always(result("lookup_car.json")))
    listing = Listing(monkeypatch, load("car.json"), load("car_seller.json"))
    car = api._cars_details(**query(schemas.ListingDetailsSchema, id=CAR_ID))
    section, uuid, link = listing.asked[0]
    assert section == "motors" and uuid == CAR_UUID and link.startswith("https://") and CAR_UUID in link
    assert car["id"] == CAR_ID and car["uuid"] == CAR_UUID


def test_a_uuid_goes_straight_to_the_listing_call(monkeypatch):
    search = Search(monkeypatch, always(EMPTY))
    listing = Listing(monkeypatch, load("car.json"), load("car_seller.json"))
    api._cars_details(id=f"uuid:{CAR_UUID}")
    assert search.calls == 0 and listing.asked == [("motors", CAR_UUID, None)]


def test_a_car_gets_its_sellers_phone_from_the_call_block(monkeypatch):
    payload = load("car.json")
    listing = Listing(monkeypatch, payload, load("car_seller.json"))
    car = api._cars_details(id=f"uuid:{CAR_UUID}")
    assert listing.profiles == [(payload["leads"]["chat"]["listing_metadata"]["categoryId"], CAR_UUID)]
    assert load("car_seller.json")["phone_number"] in json.dumps(car)
    assert not isinstance(car, api.DontCache)


def test_the_phone_switch_and_a_seller_without_a_phone(monkeypatch):
    listing = Listing(monkeypatch, load("car.json"), load("car_seller.json"))
    monkeypatch.setattr(config, "DUBIZZLE_SELLER_PHONES", False)
    api._cars_details(id=f"uuid:{CAR_UUID}")
    assert listing.profiles == []
    monkeypatch.setattr(config, "DUBIZZLE_SELLER_PHONES", True)
    payload = load("car.json")
    payload["leads"]["is_phone_number_available"] = False
    listing = Listing(monkeypatch, payload, load("car_seller.json"))
    api._cars_details(id=f"uuid:{CAR_UUID}")
    assert listing.profiles == []


@pytest.mark.parametrize("error", [DubizzleSignInOnly("sign in"), DubizzleNotFound("gone")])
def test_a_seller_block_the_site_withholds_leaves_the_car_cacheable(monkeypatch, error):
    Listing(monkeypatch, load("car.json"), error)
    car = api._cars_details(id=f"uuid:{CAR_UUID}")
    assert isinstance(car, dict) and car["uuid"] == CAR_UUID


@pytest.mark.parametrize("error", [DubizzleBlocked("refused"), DubizzleUpstreamError("HTTP 500")])
def test_a_seller_block_that_failed_sends_the_car_out_uncached(monkeypatch, error):
    Listing(monkeypatch, load("car.json"), error)
    car = api._cars_details(id=f"uuid:{CAR_UUID}")
    assert isinstance(car, api.DontCache) and car.data["uuid"] == CAR_UUID
    assert api.cars_details(id=f"uuid:{CAR_UUID}")["uuid"] == CAR_UUID      # the route gets the plain record


def test_classifieds_and_jobs_never_ask_for_the_seller_block(monkeypatch):
    listing = Listing(monkeypatch, load("classified.json"), load("car_seller.json"))
    ad = api._classifieds_details(id="uuid:" + load("classified.json")["listing"]["uuid"].replace("-", ""))
    assert ad["title"] and listing.profiles == [] and listing.asked[0][0] == "classified"
    listing = Listing(monkeypatch, load("job.json"), load("car_seller.json"))
    job = api._jobs_details(id="uuid:" + load("job.json")["listing"]["uuid"].replace("-", ""))
    assert job["title"] and listing.profiles == [] and listing.asked[0][0] == "jobs"


def test_a_listing_of_another_section_names_its_own_endpoint(monkeypatch):
    # by uuid: the listing call answers any section's listing, the answer says which it is
    Listing(monkeypatch, load("classified.json"))
    with pytest.raises(DubizzleNotFound, match="is a classified ad, not one of cars: ask /dubizzle/classifieds/details"):
        api._cars_details(id="uuid:" + "e7f7d306b2c6462f8e5b145103e2fa5a")
    # by number: the search row says it before any listing call
    Search(monkeypatch, always(result("lookup_car.json")))
    listing = Listing(monkeypatch, load("car.json"))
    with pytest.raises(DubizzleNotFound, match="is a motors listing, not one of jobs: ask /dubizzle/cars/details"):
        api._jobs_details(id=f"id:{CAR_ID}")
    assert listing.asked == []
    Search(monkeypatch, always(result("lookup_property.json")))
    with pytest.raises(DubizzleNotFound, match="is a property, not one of cars: ask /dubizzle/properties/details"):
        api._cars_details(id="id:28226981")


def test_an_unknown_listing_is_not_found(monkeypatch):
    Search(monkeypatch, always(result("lookup_not_found.json")))
    Listing(monkeypatch, DubizzleNotFound("HTTP 404"))
    with pytest.raises(DubizzleNotFound, match="dubizzle has no listing 1 "):
        api._cars_details(id="id:1")
    with pytest.raises(DubizzleNotFound, match=f"dubizzle has no listing {CAR_UUID} "):
        api._cars_details(id=f"uuid:{CAR_UUID}")


def test_two_listings_sharing_a_number_are_told_apart_by_section(monkeypatch):
    car, home = result("lookup_car.json")["hits"][0], result("lookup_property.json")["hits"][0]
    Search(monkeypatch, always({"hits": [{**home, "id": CAR_ID}, car], "nbHits": 2}))
    assert api._pick(f"id:{CAR_ID}", "cars")["uuid"] == CAR_UUID
    assert api._pick(f"id:{CAR_ID}", "properties")["section"] == "property"


# ---- properties/details ------------------------------------------------------------

def test_a_property_is_asked_by_its_link(monkeypatch):
    asked = []
    monkeypatch.setattr(api.fetch, "fetch_property", lambda link: asked.append(link) or load("property_rent.json"))
    search = Search(monkeypatch, always(result("lookup_property.json")))
    home = api._properties_details(id="id:28226981")
    link = search.requests[0] and asked[0]
    assert link.startswith("https://") and "/property-for-" in link and home["title"]
    given = "https://dubai.dubizzle.com/property-for-rent/residential/apartmentflat/2026/11/17/x-2-605098/"
    api._properties_details(id=f"link:{given}")
    assert asked[1] == given and search.calls == 1          # a link needs no lookup


def test_an_unknown_property_and_a_number_of_another_section(monkeypatch):
    def gone(link):
        raise DubizzleNotFound("HTTP 404")
    monkeypatch.setattr(api.fetch, "fetch_property", gone)
    with pytest.raises(DubizzleNotFound, match="dubizzle has no property https://dubai.dubizzle.com/x/ "):
        api._properties_details(id="link:https://dubai.dubizzle.com/x/")
    Search(monkeypatch, always(result("lookup_car.json")))
    with pytest.raises(DubizzleNotFound, match="is a motors listing, not one of properties"):
        api._properties_details(id=f"id:{CAR_ID}")


# ---- suggestions, locations --------------------------------------------------------

def test_suggestions_and_locations(monkeypatch):
    search = Search(monkeypatch, always(result("suggestions.json")))
    out = api._search_suggestions(**query(schemas.SearchSuggestionsSchema, query="iph"))
    assert search.requests[0]["indexName"] == refs.SUGGESTION_INDEXES["all"] and search.requests[0]["hitsPerPage"] == 10
    assert out["query"] == "iph" and out["section"] == "all" and out["count"] == len(out["suggestions"]) > 0
    search = Search(monkeypatch, always(result("locations.json")))
    out = api._locations_autocomplete(**query(schemas.LocationsAutocompleteSchema, query="marina", city="dubai"))
    request = search.requests[0]
    assert (request["indexName"], request["query"], request["filters"], request["hitsPerPage"]) == (
        refs.LOCATIONS_INDEX, "marina", '("city.id"=2)', 20)
    assert out["count"] == len(out["locations"]) > 0


# ---- agents, agencies, projects ----------------------------------------------------

def test_agents_search_names_the_category_so_an_agent_comes_back_once(monkeypatch):
    search = Search(monkeypatch, always(result("search_agents.json")))
    out = api._agents_search(**query(schemas.AgentsSearchSchema, purpose="sale", city="dubai", language="russian",
                                     agency_id=300393))
    assert search.requests[0]["indexName"] == refs.AGENTS_INDEX
    assert search.filters() == ['("category_slug":"property-for-sale/residential")', '("completion_status":"all")',
                                '("city_id"=2)', '("languages.en":"Russian")', '("agency_id"=300393)']
    assert out["agents"]


def test_agents_search_names_one_place_whose_counts_the_rows_carry(monkeypatch):
    # an agent has a record per place: without a place the search answers any one of them, with its counts
    search = Search(monkeypatch, always(result("search_agents.json")))
    api._agents_search(**query(schemas.AgentsSearchSchema))
    assert search.filters() == ['("category_slug":"property-for-rent/residential")', '("city_id"=4)']    # the whole UAE
    # the record of an area or a building carries no city: asked with one, nothing would match
    search = Search(monkeypatch, always(result("search_agents.json")))
    api._agents_search(**query(schemas.AgentsSearchSchema, city="dubai", location_id=59))
    assert search.filters() == ['("category_slug":"property-for-rent/residential")',
                                '("location_id"=59 OR "building_id"=59)']


@pytest.mark.parametrize("params,existing,message", [
    ({"location_id": 7}, (), "no location with the id 7"),
    ({"language": "klingon"}, (), "lists the language 'Klingon'"),
    ({"agency_id": 4}, (), "no agency with the id 4"),
])
def test_agents_search_names_what_does_not_exist(monkeypatch, params, existing, message):
    Search(monkeypatch, empty_unless_exists(*existing))
    with pytest.raises(DubizzleNotFound, match=message):
        api._agents_search(**query(schemas.AgentsSearchSchema, **params))


def _agent_search(slug="lorana-properties-191110", total=14, checked=5, truchecked=2):
    def answer(request):
        if request["indexName"] == refs.AGENTS_INDEX:
            return {"hits": [{"slug": slug}] if slug else [], "nbHits": 1 if slug else 0}
        if "truchecked" in request["filters"]:
            return {"hits": [], "nbHits": truchecked}
        if "checked" in request["filters"]:
            return {"hits": [], "nbHits": checked}
        return {"hits": [], "nbHits": total}
    return answer


def test_an_agents_number_becomes_the_slug_its_profile_is_asked_by(monkeypatch):
    asked = []
    monkeypatch.setattr(api.fetch, "fetch_agent", lambda slug: asked.append(slug) or load("agent.json"))
    search = Search(monkeypatch, _agent_search())
    agent = api._agents_details(id="191110")
    assert search.calls == 1 and [r["filters"] for r in search.requests] == [
        "id=191110", "(agent_profile.id=191110)", '(agent_profile.id=191110) AND (verification_state:"checked")',
        '(agent_profile.id=191110) AND (verification_state:"truchecked")']
    assert asked == ["lorana-properties-191110"]
    assert (agent["listings_count"], agent["checked_listings_count"], agent["truchecked_listings_count"]) == (14, 5, 2)
    api._agents_details(id="someone-else-191110")
    assert asked[-1] == "someone-else-191110"               # a slug is asked as given


def test_an_unknown_agent_is_not_found(monkeypatch):
    def gone(slug):
        raise DubizzleNotFound("HTTP 404")
    monkeypatch.setattr(api.fetch, "fetch_agent", gone)
    Search(monkeypatch, _agent_search(slug=None, total=0, checked=0, truchecked=0))
    with pytest.raises(DubizzleNotFound, match="dubizzle has no agent 5 "):
        api._agents_details(id="5")
    with pytest.raises(DubizzleNotFound, match="dubizzle has no agent nobody-5 "):
        api._agents_details(id="nobody-5")


def test_agent_and_agency_listings(monkeypatch):
    search = Search(monkeypatch, always(result("search_properties.json")))
    out = api._agents_listings(**query(schemas.AgentListingsSchema, id="lorana-properties-191110", page=2))
    assert search.requests[0]["indexName"] == refs.ALL_INDEX and search.requests[0]["page"] == 1
    assert search.filters() == ["(agent_profile.id=191110)"]
    assert list(out) == ["agent_id", "properties", "pagination"] and out["agent_id"] == 191110
    search = Search(monkeypatch, always(result("search_properties.json")))
    out = api._agencies_listings(**query(schemas.AgencyListingsSchema, id="300393"))
    assert search.filters() == ["(agent.id=300393)"] and out["agency_id"] == 300393
    Search(monkeypatch, empty_unless_exists())
    with pytest.raises(DubizzleNotFound, match="dubizzle has no agent 5 "):
        api._agents_listings(id="5", page=1)
    with pytest.raises(DubizzleNotFound, match="dubizzle has no agency 5 "):
        api._agencies_listings(id="5", page=1)


def test_an_agent_without_listings_answers_an_empty_page(monkeypatch):
    Search(monkeypatch, empty_unless_exists("id=191110"))
    out = api._agents_listings(id="191110", page=1)
    assert out["properties"] == [] and out["pagination"]["total_count"] == 0


def test_an_agencys_number_becomes_its_slug_and_brings_its_counts(monkeypatch):
    asked = []
    monkeypatch.setattr(api.fetch, "fetch_agency", lambda slug: asked.append(slug) or load("agency.json"))
    row = result("search_agencies.json")["hits"][0]

    def answer(request):
        if request["indexName"] == refs.AGENCIES_INDEX:
            return {"hits": [row], "nbHits": 1}
        return {"hits": [], "nbHits": 321}
    search = Search(monkeypatch, answer)
    agency = api._agencies_details(id="300393")
    assert [r["filters"] for r in search.requests] == ["dbz_id=300393", "(agent.id=300393)"]
    assert asked == [row["slug"]] and agency["listings_count"] == 321
    Search(monkeypatch, always(EMPTY))
    with pytest.raises(DubizzleNotFound, match="dubizzle has no agency 9 "):
        api._agencies_details(id="9")


def test_agencies_search(monkeypatch):
    search = Search(monkeypatch, always(result("search_agencies.json")))
    out = api._agencies_search(**query(schemas.AgenciesSearchSchema, query="lorana"))
    assert (search.requests[0]["indexName"], search.requests[0]["query"], search.requests[0]["filters"]) == (
        refs.AGENCIES_INDEX, "lorana", "")
    assert out["agencies"]


def test_projects_search_and_details(monkeypatch):
    search = Search(monkeypatch, always(result("search_projects.json")))
    out = api._projects_search(**query(schemas.ProjectsSearchSchema, developer="Emaar", handover_year=2027, bedrooms=2,
                                       city="dubai"))
    assert search.filters() == ['("city.id"=2)', '("developer.name.en":"Emaar")', "(handover_year=2027)", "(bedrooms=2)"]
    assert out["projects"]
    Search(monkeypatch, empty_unless_exists())
    with pytest.raises(DubizzleNotFound, match="no developer named 'Nobody'"):
        api._projects_search(**query(schemas.ProjectsSearchSchema, developer="Nobody"))

    asked = []
    monkeypatch.setattr(api.fetch, "fetch_project", lambda slug: asked.append(slug) or load("project.json"))
    search = Search(monkeypatch, always({"hits": [{"slug": "/reportage-properties-developer/reportage-hills/"}],
                                         "nbHits": 1}))
    project = api._projects_details(id="10653")
    assert search.requests[0]["filters"] == "id=10653" and asked == ["reportage-properties-developer/reportage-hills"]
    assert project["name"]
    api._projects_details(id="emaar/the-oasis")
    assert asked[-1] == "emaar/the-oasis" and search.calls == 1
    Search(monkeypatch, always(EMPTY))
    with pytest.raises(DubizzleNotFound, match="dubizzle has no new project 9 "):
        api._projects_details(id="9")


def test_projects_search_keeps_studio_as_zero_bedrooms(monkeypatch):
    search = Search(monkeypatch, always(result("search_projects.json")))
    api._projects_search(**query(schemas.ProjectsSearchSchema, bedrooms=0))
    assert search.filters() == ["(bedrooms=0)"]


# ---- sellers, businesses -----------------------------------------------------------

def test_a_sellers_page_and_the_page_past_its_last(monkeypatch):
    asked = []

    def fetch_seller(uuid, page=1):
        asked.append((uuid, page))
        if page > 1:
            raise DubizzleNotFound("HTTP 404")
        return load("seller.json")
    monkeypatch.setattr(api.fetch, "fetch_seller", fetch_seller)
    first = api._sellers_details(id="s-1", page=1)
    assert first["listings"] and first["pagination"]["page"] == 1 and first["pagination"]["has_next"] is False
    assert first["pagination"]["total_pages"] == 1 and first["pagination"]["total_count"] == first["listings_count"] == 2
    assert first["pagination"]["items_per_page"] == 12
    past = api._sellers_details(id="s-1", page=4)
    assert past["listings"] == [] and past["pagination"]["page"] == 4 and past["pagination"]["has_next"] is False
    assert {k: v for k, v in past.items() if k not in ("listings", "pagination")} == {
        k: v for k, v in first.items() if k not in ("listings", "pagination")}
    assert asked == [("s-1", 1), ("s-1", 4), ("s-1", 1)]


def test_a_seller_with_more_pages_says_so(monkeypatch):
    payload = load("seller.json")
    payload["next"] = "https://uae.dubizzle.com/all/svc/buyer/api/v1/seller-profile/s-1/?page=2"
    monkeypatch.setattr(api.fetch, "fetch_seller", lambda uuid, page=1: payload)
    payload["count"] = 50
    seller = api._sellers_details(id="s-1", page=1)
    assert seller["pagination"] == {"page": 1, "items_per_page": 12, "has_next": True, "total_pages": 5, "total_count": 50}


def test_an_unknown_seller_is_not_found(monkeypatch):
    def gone(uuid, page=1):
        raise DubizzleNotFound("HTTP 404")
    monkeypatch.setattr(api.fetch, "fetch_seller", gone)
    with pytest.raises(DubizzleNotFound, match="no public seller profile s-9"):
        api._sellers_details(id="s-9", page=1)
    with pytest.raises(DubizzleNotFound, match="no public seller profile s-9"):
        api._sellers_details(id="s-9", page=3)


def test_business_details_and_reviews(monkeypatch):
    cursors = []
    monkeypatch.setattr(api.fetch, "fetch_business", lambda uuid: load("business.json"))
    monkeypatch.setattr(api.fetch, "fetch_business_reviews",
                        lambda uuid, cursor=None: cursors.append(cursor) or load("business_reviews.json"))
    business = api._businesses_details(id=BUSINESS)
    assert business["name"]
    reviews = api._businesses_reviews(**query(schemas.BusinessReviewsSchema, id=BUSINESS))
    assert list(reviews)[0] == "business_id" and reviews["business_id"] == BUSINESS
    assert reviews["reviews"] and reviews["reviews_count"] == len(reviews["reviews"]) and reviews["next_cursor"] is None
    api._businesses_reviews(id=BUSINESS, cursor="abc")
    assert cursors == [None, "abc"]


def test_reviews_of_a_business_that_does_not_exist_are_not_found(monkeypatch):
    nothing = {"items_per_page": 10, "review_score": None, "total_number_of_reviews": 0, "next": None,
               "previous": None, "reviews": []}
    monkeypatch.setattr(api.fetch, "fetch_business_reviews", lambda uuid, cursor=None: nothing)

    def gone(uuid):
        raise DubizzleNotFound("HTTP 404")
    monkeypatch.setattr(api.fetch, "fetch_business", gone)
    with pytest.raises(DubizzleNotFound, match="dubizzle has no business profile b-9"):
        api._businesses_reviews(id="b-9", cursor=None)
    # a real business nobody reviewed: an empty list
    monkeypatch.setattr(api.fetch, "fetch_business", lambda uuid: load("business.json"))
    out = api._businesses_reviews(id=BUSINESS, cursor=None)
    assert out["reviews"] == [] and out["reviews_count"] == 0


def test_a_cursor_the_site_refuses_is_a_bad_request(monkeypatch):
    def refuse(uuid, cursor=None):
        raise DubizzleBadRequest("HTTP 400")
    monkeypatch.setattr(api.fetch, "fetch_business_reviews", refuse)
    with pytest.raises(DubizzleBadRequest, match="cursor is not one this business's reviews gave"):
        api._businesses_reviews(id=BUSINESS, cursor="zzz")
