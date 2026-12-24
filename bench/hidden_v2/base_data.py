"""Values that look like the columns of real tables: cities, product codes, prices, dates.

The rest of the generator works with "kinds". A kind knows its type, possible column
names, and how to make a pool: a list of different values the column is filled from.
"""

import datetime
import string
from dataclasses import dataclass
from typing import Callable

import numpy as np

# Words that mean "missing" in many programs. No normal value may be one of these.
MISSING_WORDS = {
    "", "-", "--", "?", ".", "na", "n/a", "#n/a", "n.a.", "nan", "null", "none", "nil",
    "missing", "unknown", "inf", "true", "false",
}

COUNTRIES = {
    "Austria": "AT", "Belgium": "BE", "Bulgaria": "BG", "Croatia": "HR", "Cyprus": "CY",
    "Czechia": "CZ", "Denmark": "DK", "Estonia": "EE", "Finland": "FI", "France": "FR",
    "Germany": "DE", "Greece": "GR", "Hungary": "HU", "Iceland": "IS", "Ireland": "IE",
    "Italy": "IT", "Latvia": "LV", "Lithuania": "LT", "Luxembourg": "LU", "Malta": "MT",
    "Netherlands": "NL", "Norway": "NO", "Poland": "PL", "Portugal": "PT", "Romania": "RO",
    "Slovakia": "SK", "Slovenia": "SI", "Spain": "ES", "Sweden": "SE", "Switzerland": "CH",
    "Serbia": "RS", "Turkey": "TR", "Ukraine": "UA", "Moldova": "MD", "Albania": "AL",
    "United Kingdom": "GB", "United States": "US", "Canada": "CA", "Mexico": "MX",
    "Brazil": "BR", "Argentina": "AR", "Chile": "CL", "Peru": "PE", "Colombia": "CO",
    "Japan": "JP", "South Korea": "KR", "China": "CN", "India": "IN", "Indonesia": "ID",
    "Vietnam": "VN", "Thailand": "TH", "Australia": "AU", "New Zealand": "NZ",
    "South Africa": "ZA", "Egypt": "EG", "Morocco": "MA", "Kenya": "KE", "Israel": "IL",
}

CURRENCIES = [
    "EUR", "USD", "GBP", "HUF", "CZK", "PLN", "RON", "SEK", "NOK", "DKK", "CHF", "BGN",
    "TRY", "UAH", "RSD", "ISK", "JPY", "CNY", "KRW", "INR", "AUD", "NZD", "CAD", "MXN",
    "BRL", "ARS", "CLP", "ZAR", "EGP", "ILS",
]

AIRPORTS = [
    "BUD", "VIE", "PRG", "WAW", "KRK", "OTP", "SOF", "ZAG", "BEG", "LJU", "MUC", "FRA",
    "BER", "HAM", "DUS", "CGN", "STR", "ZRH", "GVA", "MXP", "FCO", "VCE", "NAP", "CDG",
    "ORY", "NCE", "LYS", "BRU", "AMS", "LUX", "LHR", "LGW", "STN", "MAN", "EDI", "DUB",
    "MAD", "BCN", "AGP", "PMI", "LIS", "OPO", "ATH", "SKG", "IST", "CPH", "ARN", "OSL",
    "HEL", "RIX", "TLL", "VNO", "KEF", "JFK", "BOS", "ORD", "LAX", "SFO", "YYZ", "NRT",
]

CITIES = [
    "Budapest", "Debrecen", "Szeged", "Pécs", "Győr", "Miskolc", "Eger", "Sopron", "Vienna",
    "Graz", "Linz", "Salzburg", "Innsbruck", "Prague", "Brno", "Ostrava", "Plzeň", "Olomouc",
    "Bratislava", "Košice", "Žilina", "Warsaw", "Kraków", "Gdańsk", "Poznań", "Lublin",
    "Katowice", "Toruń", "Bucharest", "Cluj", "Brașov", "Iași", "Oradea", "Sofia", "Plovdiv",
    "Varna", "Zagreb", "Split", "Rijeka", "Belgrade", "Novi Sad", "Niš", "Ljubljana", "Maribor",
    "Berlin", "Hamburg", "Munich", "Cologne", "Frankfurt", "Stuttgart", "Düsseldorf",
    "Leipzig", "Dresden", "Nürnberg", "Münster", "Lübeck", "Würzburg", "Bonn", "Bremen",
    "Zürich", "Genève", "Basel", "Bern", "Lausanne", "Lugano", "Paris", "Lyon", "Marseille",
    "Toulouse", "Nice", "Nantes", "Bordeaux", "Lille", "Rennes", "Orléans", "Besançon",
    "Saint-Étienne", "Brussels", "Antwerp", "Ghent", "Liège", "Bruges", "Amsterdam",
    "Rotterdam", "Utrecht", "Eindhoven", "Groningen", "The Hague", "London", "Leeds",
    "Manchester", "Liverpool", "Bristol", "Sheffield", "York", "Oxford", "Cambridge",
    "Edinburgh", "Glasgow", "Cardiff", "Belfast", "Dublin", "Cork", "Galway", "Madrid",
    "Barcelona", "Valencia", "Seville", "Bilbao", "Málaga", "Córdoba", "Cádiz", "A Coruña",
    "Almería", "Lisbon", "Porto", "Braga", "Coimbra", "Évora", "Rome", "Milan", "Turin",
    "Naples", "Bologna", "Florence", "Venice", "Verona", "Genoa", "Palermo", "Athens",
    "Thessaloniki", "Patras", "Istanbul", "Ankara", "Copenhagen", "Aarhus", "Odense",
    "Stockholm", "Malmö", "Göteborg", "Jönköping", "Umeå", "Uppsala", "Oslo", "Bergen",
    "Trondheim", "Helsinki", "Tampere", "Turku", "Jyväskylä", "Tallinn", "Tartu", "Riga",
    "Vilnius", "Kaunas", "Reykjavik",
]

FIRST_NAMES = [
    "Anna", "Péter", "Júlia", "László", "Eszter", "Gábor", "Kata", "Máté", "Zsófia", "Bence",
    "Maria", "Jan", "Petra", "Tomáš", "Lucie", "Karel", "Ewa", "Paweł", "Agnieszka", "Marek",
    "Elena", "Andrei", "Ioana", "Mihai", "Hans", "Greta", "Jürgen", "Lena", "Felix", "Claire",
    "Hugo", "Chloé", "Louis", "Sofia", "Marco", "Giulia", "Luca", "Carlos", "Lucía", "Diego",
    "Emma", "Oliver", "Grace", "Harry", "Alice", "James", "Olivia", "Erik", "Ingrid", "Lars",
]

LAST_NAMES = [
    "Nagy", "Kovács", "Tóth", "Szabó", "Horváth", "Varga", "Kiss", "Molnár", "Németh", "Farkas",
    "Novák", "Dvořák", "Svoboda", "Černý", "Kowalski", "Nowak", "Zieliński", "Popescu",
    "Ionescu", "Müller", "Schmidt", "Schneider", "Fischer", "Weber", "Wagner", "Becker",
    "Dubois", "Moreau", "Laurent", "Rossi", "Russo", "Ferrari", "Bianchi", "García", "López",
    "Martínez", "Fernández", "Silva", "Santos", "Smith", "Jones", "Taylor", "Brown", "Wilson",
    "Evans", "Walker", "Hansen", "Nielsen", "Johansson", "Lindberg", "Virtanen", "Korhonen",
]

STREETS = [
    "Main Street", "Station Road", "Church Lane", "Park Avenue", "Mill Road", "High Street",
    "River Walk", "Market Square", "School Lane", "Garden Street", "King Street", "Oak Drive",
    "Victoria Road", "Bridge Street", "Hill View", "West End", "Harbour Way", "North Road",
    "Queen Street", "Forest Close", "Lake Drive", "Castle Hill", "Canal Street", "Elm Grove",
]

SENTENCE_WORDS = [
    "order", "customer", "called", "about", "late", "delivery", "refund", "sent", "invoice",
    "checked", "by", "phone", "new", "address", "please", "confirm", "before", "monday",
    "package", "damaged", "returned", "to", "warehouse", "waiting", "for", "approval", "second",
    "reminder", "contract", "signed", "parts", "missing", "replaced", "under", "warranty",
    "visit", "planned", "next", "week", "no", "answer", "email", "with", "documents",
]

STATUSES = [
    "open", "closed", "pending", "cancelled", "shipped", "delivered", "returned", "on hold",
    "in progress", "approved", "rejected", "draft", "archived", "paid", "overdue", "refunded",
]

DEPARTMENTS = [
    "Sales", "Marketing", "Finance", "Legal", "Logistics", "Production", "Research", "Support",
    "Purchasing", "Quality Control", "Human Resources", "IT Services", "Maintenance", "Security",
    "Customer Care", "Training",
]

COLOURS = [
    "red", "blue", "green", "black", "white", "grey", "yellow", "orange", "brown", "purple",
    "pink", "beige", "silver", "gold", "navy", "turquoise", "cream", "maroon",
]

MATERIALS = [
    "steel", "aluminium", "copper", "brass", "oak", "pine", "beech", "glass", "ceramic",
    "cotton", "wool", "linen", "leather", "rubber", "plastic", "paper", "concrete", "marble",
]

PAYMENTS = [
    "Credit card", "Debit card", "Bank transfer", "Cash", "PayPal", "Voucher", "Direct debit",
    "Cheque", "Apple Pay", "Google Pay", "Instalments", "Cash on delivery",
]

SHIPPING = [
    "Standard", "Express", "Overnight", "Pickup", "Courier", "Freight", "Economy", "Same day",
    "Parcel locker", "Registered mail", "Sea", "Rail",
]

CATEGORIES = [
    "Books", "Toys", "Garden", "Kitchen", "Furniture", "Electronics", "Clothing", "Shoes",
    "Sports", "Music", "Films", "Games", "Health", "Beauty", "Jewellery", "Office", "Pets",
    "Tools", "Lighting", "Bathroom", "Baby", "Travel", "Food", "Drinks", "Stationery", "Cycling",
]

JOB_TITLES = [
    "Accountant", "Analyst", "Engineer", "Technician", "Manager", "Director", "Assistant",
    "Driver", "Nurse", "Teacher", "Designer", "Electrician", "Plumber", "Chef", "Cashier",
    "Receptionist", "Translator", "Lawyer", "Architect", "Librarian", "Pharmacist", "Operator",
]


@dataclass
class Kind:
    """One sort of column. `largest` is how many different values a pool can have."""

    type: str  # "text", "int", "decimal", "date" or "timestamp"
    names: list
    make: Callable  # make(rng, size) returns `size` different values in random order
    largest: int
    decimals: int | None = None  # for "decimal": digits after the point, None = all digits


def from_list(values):
    """A pool drawn from a fixed list."""

    def make(rng, size):
        order = rng.permutation(len(values))[:size]
        return [values[i] for i in order]

    return make


def collect(rng, size, draw):
    """Call `draw` until there are `size` different values. A dict keeps their order."""
    found = {}
    while len(found) < size:
        found[draw(rng)] = True
    return list(found)


def from_draw(draw):
    """A pool made by calling `draw(rng)` again and again."""

    def make(rng, size):
        return collect(rng, size, draw)

    return make


def pick(rng, values):
    """One random element of a list."""
    return values[int(rng.integers(len(values)))]


def code(pattern):
    """Codes such as AB-1234 from a pattern: L is a letter, D a digit, the rest stays."""

    def draw(rng):
        while True:
            text = ""
            for sign in pattern:
                if sign == "L":
                    text += pick(rng, string.ascii_uppercase)
                elif sign == "D":
                    text += pick(rng, string.digits)
                else:
                    text += sign
            if text.lower() not in MISSING_WORDS:
                return text

    return from_draw(draw)


def draw_person(rng):
    return pick(rng, FIRST_NAMES) + " " + pick(rng, LAST_NAMES)


def draw_address(rng):
    return f"{int(rng.integers(1, 200))} {pick(rng, STREETS)}, {pick(rng, CITIES)}"


def draw_street(rng):
    return f"{pick(rng, STREETS)} {int(rng.integers(1, 200))}"


def draw_email(rng):
    letters = "".join(pick(rng, string.ascii_lowercase) for _ in range(int(rng.integers(4, 9))))
    host = pick(rng, ["example.com", "example.org", "mail.example.net", "shop.example.com"])
    return f"{letters}{int(rng.integers(1, 99))}@{host}"


def draw_sentence(rng):
    words = [pick(rng, SENTENCE_WORDS) for _ in range(int(rng.integers(3, 8)))]
    return " ".join(words).capitalize()


def whole_number(low, high):
    return from_draw(lambda rng: int(rng.integers(low, high + 1)))


def skewed_number(middle, spread, decimals):
    """Positive numbers with many small and a few large ones, like prices."""

    def draw(rng):
        value = float(middle * np.exp(rng.normal(0, spread)))
        return round(value, decimals) if decimals is not None else value

    return from_draw(draw)


def even_number(low, high, decimals):
    """Numbers spread evenly from low to high."""

    def draw(rng):
        value = float(rng.uniform(low, high))
        # Adding 0.0 turns -0.0 into 0.0.
        return round(value, decimals) + 0.0 if decimals is not None else value

    return from_draw(draw)


def make_dates(rng, size):
    """Different days from a range of 800 to 2,500 days.

    The last two are the ends of the range, so a column that uses the whole pool
    always covers more than a year.
    """
    first = datetime.date(2017, 1, 1) + datetime.timedelta(days=int(rng.integers(0, 1000)))
    length = int(rng.integers(800, 2501))
    size = min(size, length + 1)
    inside = rng.permutation(np.arange(1, length))[: size - 2]
    return [first + datetime.timedelta(days=int(day)) for day in [*inside, 0, length]]


def make_timestamps(rng, size):
    """Different moments with random hours, minutes and seconds, in a range as above.

    The first and the last day of the range are always in the pool.
    """
    first = datetime.datetime(2017, 1, 1) + datetime.timedelta(days=int(rng.integers(0, 1000)))
    length = int(rng.integers(800, 2501)) * 86400

    def moment(low, high):
        return first + datetime.timedelta(seconds=int(rng.integers(low, high)))

    pool = [moment(0, 86400), moment(length - 86400, length)]
    pool += collect(rng, size - 2, lambda rng: moment(86400, length - 86400))
    return [pool[i] for i in rng.permutation(size)]


KINDS = {
    # Text codes
    "country_code": Kind("text", ["country", "country_code", "origin", "market"], from_list(list(COUNTRIES.values())), 58),
    "currency": Kind("text", ["currency", "account_currency", "price_currency"], from_list(CURRENCIES), 30),
    "airport": Kind("text", ["airport", "departure", "arrival", "hub"], from_list(AIRPORTS), 60),
    "product_code": Kind("text", ["product_code", "sku", "item", "spare_part"], code("LL-DDDD"), 3000),
    "warehouse": Kind("text", ["warehouse", "depot", "storage"], code("WH-DD"), 60),
    "cost_center": Kind("text", ["cost_center", "budget_line", "project_code"], code("CCDDDL"), 3000),
    "shelf": Kind("text", ["shelf", "location", "bin"], code("LDD-D"), 2000),
    "order_ref": Kind("text", ["order_ref", "invoice_no", "contract_no"], code("LLL-DDDDDD"), 3000),
    # Words and longer text
    "status": Kind("text", ["status", "order_status", "state", "stage"], from_list(STATUSES), 16),
    "department": Kind("text", ["department", "team", "unit"], from_list(DEPARTMENTS), 16),
    "colour": Kind("text", ["colour", "frame_colour", "cover_colour"], from_list(COLOURS), 18),
    "material": Kind("text", ["material", "surface", "main_material"], from_list(MATERIALS), 18),
    "payment": Kind("text", ["payment", "payment_method", "refund_method"], from_list(PAYMENTS), 12),
    "shipping": Kind("text", ["shipping", "delivery_type", "carrier_service"], from_list(SHIPPING), 12),
    "category": Kind("text", ["category", "product_group", "section"], from_list(CATEGORIES), 26),
    "job_title": Kind("text", ["job_title", "position", "role"], from_list(JOB_TITLES), 22),
    "country_name": Kind("text", ["country_name", "nationality", "made_in"], from_list(list(COUNTRIES)), 58),
    "city": Kind("text", ["city", "billing_city", "delivery_city", "branch", "birthplace"], from_list(CITIES), len(CITIES)),
    "person": Kind("text", ["name", "contact", "customer", "sales_rep", "manager"], from_draw(draw_person), 1500),
    "street": Kind("text", ["street", "billing_street", "delivery_street"], from_draw(draw_street), 1500),
    "address": Kind("text", ["address", "site_address", "home_address"], from_draw(draw_address), 3000),
    "email": Kind("text", ["email", "contact_email", "invoice_email"], from_draw(draw_email), 3000),
    "comment": Kind("text", ["comment", "note", "remark", "description"], from_draw(draw_sentence), 3000),
    # Whole numbers
    "region_number": Kind("int", ["region", "zone", "district"], whole_number(1, 60), 50),
    "reason_code": Kind("int", ["reason_code", "error_code", "return_code"], whole_number(100, 599), 400),
    "postal_code": Kind("int", ["postal_code", "billing_zip", "delivery_zip"], whole_number(1000, 9999), 3000),
    "account": Kind("int", ["account", "ledger", "customer_no", "supplier_no"], whole_number(100000, 999999), 3000),
    "year": Kind("int", ["year", "model_year", "built"], whole_number(1965, 2026), 55),
    "quantity": Kind("int", ["quantity", "stock", "ordered", "reserved"], whole_number(0, 5000), 3000),
    # Numbers with decimals
    "price": Kind("decimal", ["price", "net_price", "list_price", "amount"], skewed_number(40, 1.2, 2), 2000, 2),
    "weight": Kind("decimal", ["weight", "net_weight", "volume"], skewed_number(5, 1.0, 3), 2000, 3),
    "rate": Kind("decimal", ["rate", "exchange_rate", "score"], even_number(0.2, 9.0, 4), 3000, 4),
    "temperature": Kind("decimal", ["temperature", "max_temp", "min_temp"], even_number(-20, 60, 1), 600, 1),
    "balance": Kind("decimal", ["balance", "difference", "margin"], even_number(-5000, 20000, 2), 3000, 2),
    "measurement": Kind("decimal", ["measurement", "sensor", "pressure"], even_number(0.5, 900, None), 3000, None),
    # Time
    "date": Kind("date", ["order_date", "due_date", "valid_from", "birth_date", "delivery_date"], make_dates, 700),
    "timestamp": Kind("timestamp", ["created_at", "updated_at", "last_login", "sent_at"], make_timestamps, 3000),
}
