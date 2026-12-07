# 🚀 Dubizzle Scraper

Dubizzle Scraper is a **free and open-source** scraper that gets you **unlimited** detailed Dubizzle data for free.

## ✨ What Can I Get?

- 🏠 **550K+ properties for sale and rent** — price, beds, baths, size, building, GPS, permits, project handover & the agent's phone and email
- 🚗 **32K+ cars for sale & 2,400+ rental cars** — make, model, trim, year, km, specs, features, daily & monthly rates and the seller's phone
- 🛍️ **400K+ classified ads** — price, condition, brand, photos & the seller's rating, plus every live listing of any seller or shop
- 🏢 **14K+ agents, 13K+ agencies & 3,000+ new projects** — phones, emails, RERA licences, every listing, handover dates & payment plans

## 🏠 Example: A Full Dubizzle Property

```json
{
  "id": 17032779,
  "title": "World-Class Branded Penthouse | Burj Khalifa View",
  "link": "https://dubai.dubizzle.com/property-for-sale/residential/apartment/2026/2/3/world-class-branded-penthouse-burj-khal-2-268997/",
  "purpose": "sale",
  "price": 23500000,
  "currency": "AED",
  "bedrooms": 4,
  "bathrooms": 5,
  "size_sqft": 5512,
  "completion_status": "off-plan",
  "description": "Penthouse for Sale in Fairmont Residences Solara Tower, Downtown Dubai…",
  "location": { "city": "Dubai", "neighbourhood": "Downtown Dubai", "building": "Fairmont Residences Solara Tower", "latitude": 25.189803551576, "longitude": 55.27186224263 },
  "permits": [{ "name": "Zone Name", "value": "Burj Khalifa" }, { "name": "RERA", "value": "142" }],
  "phone": "+971565715233",
  "email": "rishabh@alhuraiz.ae",
  "agent": { "name": "Rishabh Motiani", "broker_number": "53286", "languages": ["English", "Hindi"] },
  "agency": { "name": "Al Huraiz Real Estate", "ded_licence_number": "220172" },
  "project": { "name": "Fairmont Residences Solara Tower", "developer": "SOL Properties", "handover": "Q3 2027", "completion_percentage": 21, "status": "Under Construction" },
  "photos_count": 16,
  "posted_at": "2026-02-03T11:52:43Z"
}
```

*Trimmed for readability.*

## 🚀 Unlimited Free Dubizzle Data — Get It in 60 Seconds

1️⃣ Clone and install:
```bash
git clone https://github.com/omkarcloud/dubizzle-scraper
cd dubizzle-scraper
python -m pip install -r requirements.txt
```

2️⃣ Start the API:
```bash
python run.py
```

Dubizzle's listing details sit behind Imperva, so the first details call opens Chrome for a few seconds to earn its cookies. Every call after that is plain HTTP, and searches never need Chrome.

Dubizzle answers your own connection, so you need no proxy. Chrome comes back about every 20 minutes for fresh cookies, at most 12 times an hour, which keeps you clear of the captcha Dubizzle shows a browser that comes too often.

3️⃣ Get your first data:
```bash
curl "http://localhost:8000/properties/details?id=17032779"
```

```json
{
  "id": 17032779,
  "uuid": "f05efabd-aab4-4a2c-bdea-ffc40e849eef",
  "title": "World-Class Branded Penthouse | Burj Khalifa View",
  "link": "https://dubai.dubizzle.com/property-for-sale/residential/apartment/2026/2/3/world-class-branded-penthouse-burj-khal-2-268997/",
  "purpose": "sale",
  "price": 23500000,
  "currency": "AED",
  "bedrooms": 4,
  "bathrooms": 5,
  "size_sqft": 5512,
  "completion_status": "off-plan",
  "location": { "city": "Dubai", "neighbourhood": "Downtown Dubai", "building": "Fairmont Residences Solara Tower" },
  "listed_by": "agent",
  "phone": "+971565715233",
  "email": "rishabh@alhuraiz.ae",
  "agency": { "id": 3909, "name": "Al Huraiz Real Estate" },
  "project": { "name": "Fairmont Residences Solara Tower", "developer": "SOL Properties", "handover": "Q3 2027" }
}
```

All 24 endpoints are now live at `http://localhost:8000`.

## 📚 Endpoints

24 endpoints cover everything you need.

| Endpoint | Path | Returns |
|---|---|---|
| Property Details | `/properties/details` | A whole property listing, permits and agent contacts included |
| Search Properties | `/properties/search` | Homes and commercial property for rent or sale, 50 per page |
| New Projects | `/projects/search`, `/projects/details` | Off-plan projects with handover dates, payment plans and units |
| Agents | `/agents/search`, `/agents/details`, `/agents/listings` | Property agents with phone, email, licence and every listing |
| Agencies | `/agencies/search`, `/agencies/details`, `/agencies/listings` | Agencies with RERA licence, service areas, agents and listings |
| Car Details | `/cars/details` | A whole car ad: specs, features and the seller's phone |
| Search Cars | `/cars/search` | Cars for sale by make, model, year, price, km and specs |
| Search Rental Cars | `/rental-cars/search` | Rental cars with daily, weekly and monthly prices |
| Ad Details / Search Classifieds | `/classifieds/details`, `/classifieds/search` | Classified ads with price, condition, photos and the seller |
| Job Details / Search Jobs | `/jobs/details`, `/jobs/search` | Jobs with salary, company, benefits, skills and experience asked |
| Search Suggestions | `/search/suggestions` | The searches Dubizzle suggests as people type |
| Search All Listings / Bulk Listings | `/listings/search`, `/listings/lookup` | Every Dubizzle listing in one search, or up to 300 by id |
| Seller Details | `/sellers/details` | A seller's profile and every live listing |
| Business Details / Business Reviews | `/businesses/details`, `/businesses/reviews` | A shop's profile, website, phone and reviews (website contacts: hosted API only) |
| Search Locations | `/locations/autocomplete` | Location ids for any area, building or city |


## 🔍 Exploring Parameters

The same API is published on RapidAPI, and its playground is the easiest place to try parameters and see raw responses. Once a request looks right, run it locally for **unlimited free** data.

1. [Subscribe to the free plan](https://rapidapi.com/OmkarCloud/api/best-dubizzle-scraper-free-1000-calls/pricing) — 1,000 calls/month, no credit card.
2. [Try the endpoints in the playground](https://rapidapi.com/OmkarCloud/api/best-dubizzle-scraper-free-1000-calls/playground) — every param is pre-filled, so you see real data in one click.
3. Copy the generated code and replace `https://best-dubizzle-scraper-free-1000-calls.p.rapidapi.com` with `http://localhost:8000`. It will now run against your local API.

```python
import requests

# generated by the playground, host swapped for the local API
response = requests.get(
    "http://localhost:8000/properties/details",
    params={"id": "17032779"},
)
print(response.json())
```

## 💬 Have Questions? We Have Answers.

You're a developer — we know how hard completing a project can be. So we offer full support: just message us and we'll reply ✅ with a solution within 1 working day.

[![Message Us on WhatsApp about Dubizzle Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/whatsapp-us.png)](https://www.omkar.cloud/l/dubizzle-scraper-github-whatsapp)

[![Ask Us by Email about Dubizzle Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/ask-on-email.png)](mailto:happy.to.help@omkar.cloud?subject=Help%20with%20Dubizzle%20Scraper%20API&body=I%20need%20help%20using%20the%20Dubizzle%20Scraper%20API.)

## ⚡ Popular Scrapers by Omkar Cloud

- [**Google Maps Scraper (3,100+ GitHub Stars)**](https://github.com/omkarcloud/google-maps-scraper) — type "dentists in New York", get every business as a ready-to-call lead list: phones, emails, websites & reviews. Up to 100K free leads/month.
- [**G2 Scraper**](https://www.omkar.cloud/tools/g2-scraper) — G2 product details, ratings & AI-found contacts
- [**Website Email Contact Scraper**](https://www.omkar.cloud/tools/website-email-contact-scraper) — emails, phones & socials from any website
- [**AliExpress Scraper**](https://www.omkar.cloud/tools/aliexpress-scraper-api) — live product details, SKU variants, stock & shipping
- [**Booking Scraper**](https://www.omkar.cloud/tools/booking-scraper) — Booking.com hotels: prices, ratings, rooms & amenities
- [**Etsy Scraper**](https://www.omkar.cloud/tools/etsy-scraper) — Etsy products: prices, discounts, shops & variations

## ⭐ Love It? [Star It ⭐!](https://github.com/omkarcloud/dubizzle-scraper)

Star the repo ⭐ and become my star hero!

It's just 1 click, but it means the world to me.

[![Star us on GitHub](https://raw.githubusercontent.com/omkarcloud/google-maps-scraper/master/screenshots/star-us.png)](https://github.com/omkarcloud/dubizzle-scraper)
