"""Cache TTL per /dubizzle/* endpoint (cache.py, keyed on the validated
params — marshmallow fills the defaults, so `?page=1` and no `page` share a
row).

Two kinds of upstream decide the numbers. A search is one call to the site's
search service: free of any cookie, so its rows stay short and fresh. A
details call rides a browser-minted cookie set, and the site allows a
browser few mints an hour (dubizzle/fetch.py), so its rows stay as long as
the data allows.
"""
from datetime import timedelta

# --- search (the site's search service, no cookie) ---------------------------------
SEARCH_CACHE = timedelta(minutes=15)        # a page of listings: new ads arrive all day, prices move
LOOKUP_CACHE = timedelta(minutes=15)        # the search rows of given ids: the same rows as a search page
DIRECTORY_CACHE = timedelta(hours=6)        # agents, agencies, new projects: the directories change over days
SUGGESTIONS_CACHE = timedelta(days=1)       # typed-text suggestions follow what people search, slowly
LOCATIONS_CACHE = timedelta(days=7)         # a place and its id do not change

# --- details (the site's JSON API, one or two cookie uses each) --------------------
LISTING_CACHE = timedelta(hours=1)          # a car, classified ad or job: price and "reserved" can change within the day
PROPERTY_CACHE = timedelta(hours=1)         # a property: price drops and availability
PROFILE_CACHE = timedelta(hours=12)         # an agent, an agency, a new project, a business: edited rarely
SELLER_CACHE = timedelta(hours=1)           # a seller with a page of their listings: the listings come and go
REVIEWS_CACHE = timedelta(hours=6)          # a business's reviews: a few a month

# --- steps shared by the endpoints ---------------------------------------------------
RESOLVE_CACHE = timedelta(days=1)           # a listing number -> its uuid and link; an agent number -> its slug
EXISTS_CACHE = timedelta(days=1)            # "this make / category / place / dealer has listings": asked only for an empty page
