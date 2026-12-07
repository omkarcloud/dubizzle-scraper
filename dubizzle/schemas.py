"""Marshmallow request schemas for every /dubizzle/* route.

ONE param per input (tripadvisor QueryOrIdField convention, never a sibling
`url` / `id` pair). `id` accepts, per endpoint:

    a listing    its number (100823333), its uuid (32 hex digits, dashes
                 allowed) or its dubizzle.com link
    an agent     its number (191110), slug (lorana-properties-191110) or link
    an agency    its number (300393), slug or link
    a project    its number (10653), developer/project slug or link
    a seller     its uuid or public-profile link
    a business   its uuid or business-profile link

A filter takes the site's own values, written as its links write them
(`city=abu-dhabi`, `body_type=suv`, `category=classified/mobile-phones-pdas`);
a value the site does not have is a 400 that lists the ones it has. A make,
model, category or place the site does not know answers 404 from the
endpoint (dubizzle/api.py asks the site).

Every search page holds 50 rows. `page` stops where the site's own search
stops (cars 10,000 rows, properties 80,000, classifieds 2,500, jobs 1,000,
agents / agencies / projects 1,000).
"""
from marshmallow import ValidationError, fields, pre_load, validate, validates_schema

from schema_fields import BaseSchema as _SharedBaseSchema
from schema_fields import (ChoiceField, CommaListField, DateField, PageField, PositiveInt, Price, RefField,
                           StrippedString, TrueOnlyFlag, Flag)
from dubizzle import refs, tables

MAX_QUERY_LENGTH = 200

# The site's search serves this many rows of a list (2026-12-05), 50 a page here.
CAR_PAGES = 200             # 10,000 cars
RENTAL_PAGES = 200
PROPERTY_PAGES = 1600       # 80,000 properties
CLASSIFIED_PAGES = 50       # 2,500 classified ads
JOB_PAGES = 20              # 1,000 jobs
LISTING_PAGES = 200         # about 10,000 rows of the all-site search
DIRECTORY_PAGES = 20        # 1,000 agents, agencies, projects
SELLER_PAGES = 500

JOB_EXPERIENCE = {"0-1-years": 0, "1-2-years": 1, "2-5-years": 2, "5-10-years": 5, "10-15-years": 10,
                  "15-plus-years": 15}
JOB_EDUCATION = {"none": 0, "high-school": 1, "bachelors": 2, "masters": 3, "phd": 4}
JOB_SALARY_RANGES = {"negotiable": 0, "under-2000": 1, "2000-3999": 2, "4000-5999": 3, "6000-7999": 4,
                     "8000-11999": 5, "12000-19999": 6, "20000-plus": 7}

_CITIES = ", ".join(tables.CITIES)
_LISTING_ID = "the listing's number (100823333), its uuid, or its dubizzle.com link"


def _desc(text):
    return {"description": text}


# ---- fields ------------------------------------------------------------------------

def _not_a_property(value):
    ref = refs.resolve_listing(value)
    if ref.startswith("link:"):
        raise ValueError("This is a property link: ask /dubizzle/properties/details.")
    return ref


def _lookup_ids(value):
    found = refs.resolve_listings(value)
    if any(ref.startswith("link:") for ref in found):
        raise ValueError("A property link cannot be looked up: send the property's number or uuid "
                         "(/dubizzle/properties/details reads the link).")
    return found


class ListingRefField(RefField):
    """A car, classified ad or job: number, uuid or link."""
    resolver = staticmethod(_not_a_property)


class PropertyRefField(RefField):
    resolver = staticmethod(refs.resolve_listing)


class LookupIdsField(RefField):
    resolver = staticmethod(_lookup_ids)


class AgentRefField(RefField):
    resolver = staticmethod(refs.resolve_agent)


class AgencyRefField(RefField):
    resolver = staticmethod(refs.resolve_agency)


class ProjectRefField(RefField):
    resolver = staticmethod(refs.resolve_project)


class SellerRefField(RefField):
    resolver = staticmethod(refs.resolve_seller)


class BusinessRefField(RefField):
    resolver = staticmethod(refs.resolve_business)


def _category_under(*sections):
    def resolve(value):
        path = refs.resolve_category(value)
        if sections and refs.section_of(path) not in sections:
            raise ValueError(f"Must start with {' or '.join(s + '/' for s in sections)} "
                             "(/dubizzle/listings/search takes any category).")
        return path
    return resolve


class CategoryField(RefField):
    """A category path as the site's links write it, or the category page's
    link. `sections` narrows it to the endpoint's own part of the site."""

    def __init__(self, *sections, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        super().__init__(resolver=_category_under(*sections), **kwargs)


class SlugField(RefField):
    """A make or model as the site's links write it (mercedes-benz, land-cruiser)."""

    def __init__(self, what, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        super().__init__(resolver=lambda value: refs.resolve_slug(value, what), **kwargs)


class TextField(StrippedString):
    """Optional free text (a search keyword, a name), at most MAX_QUERY_LENGTH characters."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("load_default", None)
        kwargs.setdefault("validate", validate.Length(max=MAX_QUERY_LENGTH))
        super().__init__(**kwargs)


class LanguageField(TextField):
    """'russian' -> 'Russian' (the site writes a language's English name capitalised)."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        return value.title() if value else None


class NamesField(CommaListField):
    """'Balcony, private-pool' -> ['balcony', 'private-pool']"""

    def _deserialize(self, value, attr, data, **kwargs):
        return super()._deserialize(str(value).lower(), attr, data, **kwargs)


class CountsField(fields.Field):
    """'1,2,3' -> [1, 2, 3]: one or several whole numbers (bedrooms, bathrooms).
    `studio` is 0 bedrooms."""

    def __init__(self, maximum=20, **kwargs):
        kwargs.setdefault("load_default", None)
        super().__init__(**kwargs)
        self.maximum = maximum

    def _deserialize(self, value, attr, data, **kwargs):
        out = []
        for raw in str(value).split(","):
            item = raw.strip().lower()
            if not item:
                continue
            if item == "studio":
                item = "0"
            if not item.isdigit() or int(item) > self.maximum:
                raise ValidationError(f"Must be whole numbers from 0 to {self.maximum}, comma-separated (e.g. 1,2).")
            if int(item) not in out:
                out.append(int(item))
        return out or None


def _city(what="listings"):
    return ChoiceField(tables.CITIES, metadata=_desc(f"only {what} of this emirate or city: {_CITIES}; default: all of the UAE"))


def _year(text):
    return fields.Integer(strict=False, load_default=None, validate=validate.Range(min=1900, max=2100), metadata=_desc(text))


def _whole(text, maximum=None):
    return fields.Integer(strict=False, load_default=None, validate=validate.Range(min=0, max=maximum), metadata=_desc(text))


def _sort(choices, default, text):
    return ChoiceField(list(choices), load_default=default, metadata=_desc(f"{text}: {', '.join(choices)}; default {default}"))


def _page(max_page):
    return PageField(max_page=max_page, metadata=_desc(f"page number, from 1 (50 rows a page, up to page {max_page})"))


# ---- cars --------------------------------------------------------------------------

class BaseSchema(_SharedBaseSchema):
    """The base of every /dubizzle/* schema."""

    @pre_load
    def empty_is_absent(self, data, **kwargs):
        """An optional param sent empty (`page=`, `sort=`: a form or an
        automation that sends every field) is the absent param. Left in, it
        lost its default, a number or a flag was refused as not valid, and a
        text with a length check was a 500 (the check got None). A required
        param sent empty is still refused."""
        required = {field.data_key or name for name, field in self.fields.items() if field.required}
        return {key: value for key, value in data.items()
                if key in required or not (isinstance(value, str) and not value.strip())}


class CarsSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("words to search for, e.g. land cruiser gxr"))
    make = SlugField("make", metadata=_desc("the make as the site's links write it: toyota, mercedes-benz"))
    model = SlugField("model", metadata=_desc("the model as the site's links write it: land-cruiser; needs make"))
    city = _city("cars")
    location_id = PositiveInt(metadata=_desc("only cars in this place: an id from /dubizzle/locations/autocomplete"))
    min_price = Price(metadata=_desc("lowest price, AED"))
    max_price = Price(metadata=_desc("highest price, AED"))
    min_year = _year("oldest model year, e.g. 2020")
    max_year = _year("newest model year, e.g. 2024")
    min_kilometers = _whole("lowest mileage, km")
    max_kilometers = _whole("highest mileage, km")
    seller_type = ChoiceField(tables.CAR_SELLER_TYPES, metadata=_desc(
        f"who sells: {', '.join(tables.CAR_SELLER_TYPES)}"))
    body_type = ChoiceField(tables.CAR_BODY_TYPES, metadata=_desc(f"body type: {', '.join(tables.CAR_BODY_TYPES)}"))
    fuel_type = ChoiceField(tables.CAR_FUEL_TYPES, metadata=_desc(f"fuel: {', '.join(tables.CAR_FUEL_TYPES)}"))
    transmission = ChoiceField(tables.CAR_TRANSMISSIONS, metadata=_desc("gearbox: manual, automatic"))
    regional_specs = ChoiceField(tables.CAR_REGIONAL_SPECS, metadata=_desc(
        f"the market the car was built for: {', '.join(tables.CAR_REGIONAL_SPECS)}"))
    is_new = TrueOnlyFlag(metadata=_desc("true = only brand-new cars"))
    inspected = TrueOnlyFlag(metadata=_desc("true = only cars dubizzle inspected"))
    has_video = TrueOnlyFlag(metadata=_desc("true = only listings with a video"))
    has_360_view = TrueOnlyFlag(metadata=_desc("true = only listings with a 360° view"))
    export_only = TrueOnlyFlag(metadata=_desc("true = only cars sold for export"))
    first_owner = TrueOnlyFlag(metadata=_desc("true = only cars with the First Owner badge"))
    dealer_id = PositiveInt(metadata=_desc("only cars of this dealer: `seller.dealer_id` of a car"))
    posted_after = DateField(bound="past", metadata=_desc("only cars posted on or after this day, YYYY-MM-DD"))
    sort = _sort(refs.CAR_SORTS, "popular", "order")
    page = _page(CAR_PAGES)

    @validates_schema
    def _model_needs_make(self, data, **kwargs):
        if data.get("model") and not data.get("make"):
            raise ValidationError("Needs make (a model name belongs to one make).", "model")
        _ordered(data, "min_price", "max_price")
        _ordered(data, "min_year", "max_year")
        _ordered(data, "min_kilometers", "max_kilometers")


def _ordered(data, low, high):
    if data.get(low) is not None and data.get(high) is not None and data[low] > data[high]:
        raise ValidationError(f"Must not be above {high}.", low)


class ListingDetailsSchema(BaseSchema):
    id = ListingRefField(metadata=_desc(_LISTING_ID))


class RentalCarsSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("words to search for, e.g. nissan patrol"))
    make = SlugField("make", metadata=_desc("the make as the site's links write it: toyota, mercedes-benz"))
    city = _city("rental cars")
    min_daily_price = Price(metadata=_desc("lowest price per day, AED"))
    max_daily_price = Price(metadata=_desc("highest price per day, AED"))
    body_type = ChoiceField(tables.RENTAL_BODY_TYPES, metadata=_desc(f"body type: {', '.join(tables.RENTAL_BODY_TYPES)}"))
    fuel_type = ChoiceField(tables.RENTAL_FUEL_TYPES, metadata=_desc(f"fuel: {', '.join(tables.RENTAL_FUEL_TYPES)}"))
    transmission = ChoiceField(tables.RENTAL_TRANSMISSIONS, metadata=_desc("gearbox: manual, automatic"))
    sort = _sort(refs.RENTAL_SORTS, "popular", "order")
    page = _page(RENTAL_PAGES)

    @validates_schema
    def _ranges(self, data, **kwargs):
        _ordered(data, "min_daily_price", "max_daily_price")


# ---- properties --------------------------------------------------------------------

class PropertiesSearchSchema(BaseSchema):
    purpose = ChoiceField(list(refs.PROPERTY_PURPOSES), load_default="rent", metadata=_desc("rent or sale; default rent"))
    category = ChoiceField(list(refs.PROPERTY_CATEGORIES), load_default="residential", metadata=_desc(
        "the part of the property section: residential, commercial, rooms, short-term-daily, short-term-monthly "
        "(rent); residential, commercial, land, multiple-units (sale); default residential"))
    property_type = SlugField("property_type", metadata=_desc(
        "the property type as the site's links write it: apartmentflat (rent), apartment (sale), villahouse, "
        "townhouse, penthouse. A wrong one answers the list of the category's types"))
    query = TextField(metadata=_desc("words to search for, e.g. burj khalifa view"))
    city = _city("properties")
    location_id = PositiveInt(metadata=_desc(
        "only properties in this area or building: an id from /dubizzle/locations/autocomplete"))
    min_price = Price(metadata=_desc("lowest price, AED (a rent is the amount of its rent period)"))
    max_price = Price(metadata=_desc("highest price, AED"))
    bedrooms = CountsField(metadata=_desc("bedrooms, one or several: 1 or 1,2,3; 0 or studio = studio"))
    bathrooms = CountsField(metadata=_desc("bathrooms, one or several: 2 or 2,3"))
    furnished = Flag(metadata=_desc("true = furnished only, false = unfurnished only"))
    min_size = Price(metadata=_desc("smallest size, square feet"))
    max_size = Price(metadata=_desc("largest size, square feet"))
    listed_by = ChoiceField(tables.LISTED_BY, metadata=_desc("who lists it: agent, landlord, developer"))
    rent_period = ChoiceField(tables.RENT_PERIODS, metadata=_desc(
        "how the rent is paid (purpose=rent): yearly, monthly, quarterly, bi-yearly"))
    amenities = NamesField(upper=False, max_items=10, metadata=_desc(
        "amenities the property must have, comma-separated, as the site's filter names them: balcony, private-pool, "
        "maids-room, shared-gym, covered-parking. A wrong one answers the full list"))
    completion_status = ChoiceField(refs.COMPLETION_STATUSES, metadata=_desc("purpose=sale: ready or off-plan"))
    has_video = TrueOnlyFlag(metadata=_desc("true = only listings with a video"))
    has_tour = TrueOnlyFlag(metadata=_desc("true = only listings with a 360° tour"))
    sort = _sort(refs.PROPERTY_SORTS, "popular", "order")
    page = _page(PROPERTY_PAGES)

    @validates_schema
    def _fits_the_section(self, data, **kwargs):
        purpose = data["purpose"]
        try:
            section = refs.property_section(purpose, data["category"])
        except ValueError as e:
            raise ValidationError(str(e).capitalize() + ".", "category")
        kinds = refs.property_types(section)
        if data.get("property_type") and data["property_type"] not in kinds:
            raise ValidationError(f"Must be one of: {', '.join(kinds)} (the types of {section}).", "property_type")
        if data.get("rent_period") and purpose != "rent":
            raise ValidationError("Only with purpose=rent.", "rent_period")
        if data.get("completion_status") and purpose != "sale":
            raise ValidationError("Only with purpose=sale.", "completion_status")
        known = refs.amenity_ids(purpose)
        for name in data.get("amenities") or []:
            if name not in known:
                raise ValidationError(f"'{name}' is not one of: {', '.join(known)}.", "amenities")
        _ordered(data, "min_price", "max_price")
        _ordered(data, "min_size", "max_size")


class PropertyDetailsSchema(BaseSchema):
    id = PropertyRefField(metadata=_desc("the property's number (28226981), its uuid, or its dubizzle.com link"))


# ---- classifieds, jobs, any listing ------------------------------------------------

class ClassifiedsSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("words to search for, e.g. sofa"))
    category = CategoryField("classified", metadata=_desc(
        "a classifieds category as the site's links write it: classified/mobile-phones-pdas/mobile-phones, or the "
        "category page's link"))
    city = _city("ads")
    min_price = Price(metadata=_desc("lowest price, AED"))
    max_price = Price(metadata=_desc("highest price, AED"))
    brand_new = TrueOnlyFlag(metadata=_desc("true = only items listed as brand new"))
    verified_seller = TrueOnlyFlag(metadata=_desc("true = only ads of verified sellers"))
    sort = _sort(refs.CLASSIFIED_SORTS, "popular", "order")
    page = _page(CLASSIFIED_PAGES)

    @validates_schema
    def _ranges(self, data, **kwargs):
        _ordered(data, "min_price", "max_price")


class JobsSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("words to search for, e.g. driver"))
    category = CategoryField("jobs", metadata=_desc(
        "a job category as the site's links write it: jobs/accounting-finance, or the category page's link"))
    city = _city("jobs")
    employment_type = ChoiceField(tables.JOB_EMPLOYMENT_TYPES, metadata=_desc(
        f"commitment: {', '.join(tables.JOB_EMPLOYMENT_TYPES)}"))
    experience = ChoiceField(JOB_EXPERIENCE, metadata=_desc(f"work experience asked: {', '.join(JOB_EXPERIENCE)}"))
    education = ChoiceField(JOB_EDUCATION, metadata=_desc(f"education asked: {', '.join(JOB_EDUCATION)}"))
    salary_range = ChoiceField(JOB_SALARY_RANGES, metadata=_desc(
        f"monthly salary, AED: {', '.join(JOB_SALARY_RANGES)}"))
    remote = TrueOnlyFlag(metadata=_desc("true = only remote jobs"))
    sort = _sort(refs.JOB_SORTS, "popular", "order")
    page = _page(JOB_PAGES)


class ListingsSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("words to search for across the whole site, e.g. iphone"))
    category = CategoryField(metadata=_desc(
        "any category as the site's links write it: motors/motorcycles, community, jobs-wanted, classified/pets"))
    city = _city()
    min_price = Price(metadata=_desc("lowest price, AED"))
    max_price = Price(metadata=_desc("highest price, AED"))
    business_id = BusinessRefField(required=False, load_default=None, metadata=_desc(
        "only the listings of this business: its uuid or business-profile link"))
    sort = _sort(refs.LISTING_SORTS, "relevance", "order")
    page = _page(LISTING_PAGES)

    @validates_schema
    def _ranges(self, data, **kwargs):
        _ordered(data, "min_price", "max_price")


class ListingsLookupSchema(BaseSchema):
    ids = LookupIdsField(metadata=_desc(
        f"up to {refs.MAX_LOOKUP} listings, comma-separated: numbers, uuids, or links of cars, ads and jobs"))


class SearchSuggestionsSchema(BaseSchema):
    query = StrippedString(required=True, validate=validate.Length(min=1, max=100), metadata=_desc(
        "the text typed so far, e.g. iph"))
    section = ChoiceField(list(refs.SUGGESTION_INDEXES), load_default="all", metadata=_desc(
        "whose suggestions: all, motors, classifieds, jobs; default all"))


class LocationsAutocompleteSchema(BaseSchema):
    query = StrippedString(required=True, validate=validate.Length(min=1, max=100), metadata=_desc(
        "a place name typed so far, e.g. marina"))
    city = _city("places")


# ---- agents, agencies, projects ----------------------------------------------------

class AgentsSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("an agent's name, or part of it"))
    purpose = ChoiceField(list(refs.AGENT_PURPOSES), load_default="rent", metadata=_desc(
        "agents with homes for rent or for sale (their listing counts are of this purpose); default rent"))
    city = _city("agents")
    location_id = PositiveInt(metadata=_desc("only agents active in this area: an id from /dubizzle/locations/autocomplete"))
    language = LanguageField(metadata=_desc("a language the agent speaks, in English: Arabic, Russian, Hindi"))
    agency_id = PositiveInt(metadata=_desc("only the agents of this agency: its number"))
    page = _page(DIRECTORY_PAGES)


class AgentSchema(BaseSchema):
    id = AgentRefField(metadata=_desc("the agent's number (191110), slug (lorana-properties-191110) or dubizzle.com link"))


class AgentListingsSchema(AgentSchema):
    page = _page(LISTING_PAGES)


class AgenciesSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("an agency's name, or part of it"))
    page = _page(DIRECTORY_PAGES)


class AgencySchema(BaseSchema):
    id = AgencyRefField(metadata=_desc("the agency's number (300393), slug (lorana-properties-300393) or dubizzle.com link"))


class AgencyListingsSchema(AgencySchema):
    page = _page(LISTING_PAGES)


class ProjectsSearchSchema(BaseSchema):
    query = TextField(metadata=_desc("a project's name, or part of it"))
    city = _city("projects")
    developer = TextField(metadata=_desc("the developer's name as the site shows it, e.g. Emaar"))
    handover_year = fields.Integer(strict=False, load_default=None, validate=validate.Range(min=2000, max=2100),
                                   metadata=_desc("the year the project is handed over, e.g. 2027"))
    bedrooms = _whole("projects with units of this many bedrooms (0 = studio)", 20)
    sort = _sort(refs.PROJECT_SORTS, "popular", "order")
    page = _page(DIRECTORY_PAGES)


class ProjectSchema(BaseSchema):
    id = ProjectRefField(metadata=_desc(
        "the project's number (10653), its developer/project slug (reportage-properties-developer/reportage-hills) "
        "or its dubizzle.com link"))


# ---- sellers, businesses -----------------------------------------------------------

class SellerSchema(BaseSchema):
    id = SellerRefField(metadata=_desc("the seller's uuid (`seller.id` of a listing) or public-profile link"))
    page = PageField(max_page=SELLER_PAGES, metadata=_desc("page of the seller's listings, from 1"))


class BusinessSchema(BaseSchema):
    id = BusinessRefField(metadata=_desc("the business's uuid (`seller.business_id` of a listing) or business-profile link"))


class BusinessReviewsSchema(BusinessSchema):
    cursor = StrippedString(required=False, load_default=None, validate=validate.Length(max=300), metadata=_desc(
        "the next page of reviews: `next_cursor` of the page before (10 reviews a page)"))
