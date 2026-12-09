import re
import unicodedata
from dataclasses import asdict, dataclass, replace

from .exceptions import InvalidSearch, UnsafeSearch


@dataclass(frozen=True)
class SearchFilters:
    keyword: str = ""
    categories: tuple[str, ...] = ()
    min_price: int | None = None
    max_price: int | None = None
    location: str = ""
    in_stock: bool = False
    sort: str = "newest"
    limit: int = 20

    def is_empty(self):
        return not (
            self.keyword
            or self.location
            or self.categories
            or self.min_price is not None
            or self.max_price is not None
            or self.in_stock
        )

    def to_dict(self):
        result = asdict(self)
        result["categories"] = list(self.categories)
        return result


def normalize_category_filters(filters: SearchFilters, category_slugs) -> SearchFilters:
    """Use known category-only phrases without weakening specific product filters."""

    def category_text(value):
        return " ".join(value.casefold().replace("-", " ").split())

    known = set(category_slugs)
    aliases = {category_text(slug): slug for slug in known}
    for slug, phrases in {
        "buah": ("buah buahan",),
        "sayuran": ("sayur", "sayur mayur", "sayur sayuran"),
    }.items():
        if slug in known:
            aliases.update({phrase: slug for phrase in phrases})
    categories = tuple(
        dict.fromkeys(
            aliases.get(category_text(category), category)
            for category in filters.categories
        )
    )
    keyword = filters.keyword
    category = aliases.get(category_text(keyword))
    if category and (not categories or categories == (category,)):
        keyword = ""
        categories = (category,)
    else:
        # Category prefixes are not product names; preserve specific commodities.
        descriptors = {
            "segar",
            "terbaik",
            "bagus",
            "berkualitas",
            "organik",
            "hidroponik",
            "lokal",
        }
        text = category_text(keyword)
        for label, slug in sorted(aliases.items(), key=lambda item: -len(item[0])):
            if not text.startswith(label + " "):
                continue
            remainder = text[len(label) + 1 :]
            if set(remainder.split()) <= descriptors and (
                not categories or categories == (slug,)
            ):
                keyword = remainder
                categories = (slug,)
                break
    # General quality preferences must not exclude products whose descriptions
    # simply omit those adjectives. Specific claims such as organic remain filters.
    keyword = " ".join(
        word
        for word in keyword.split()
        if word.casefold() not in {"segar", "terbaik", "bagus", "berkualitas"}
    )
    return replace(filters, keyword=keyword, categories=categories)


RECOMMEND_PATTERN = re.compile(r"rekom|saran|terbaik")


def is_recommendation(prompt: str, intent: str = "search") -> bool:
    return intent == "recommend" or bool(RECOMMEND_PATTERN.search(prompt.casefold()))


def recommendation_defaults(
    prompt: str, filters: SearchFilters, *, intent: str = "search"
) -> SearchFilters:
    """Recommendations favour available stock and the best listed price."""
    if not is_recommendation(prompt, intent):
        return filters
    filters = replace(filters, in_stock=True)
    if filters.sort == "newest" and not re.search(
        r"terbaru|newest|terakhir", prompt.casefold()
    ):
        filters = replace(filters, sort="price_asc")
    return filters


def validate_prompt(value: object) -> str:
    if not isinstance(value, str):
        raise InvalidSearch("Tulis kebutuhan pencarian, maksimal 500 kata.")
    if len(value) > 5000:
        raise InvalidSearch("Prompt maksimal 5.000 karakter, termasuk spasi.")
    if not value.strip() or len(value.split()) > 500:
        raise InvalidSearch("Tulis kebutuhan pencarian, maksimal 500 kata.")
    if any(
        unicodedata.category(c).startswith("C") and c not in "\n\t\r" for c in value
    ):
        raise InvalidSearch("Prompt memuat karakter kontrol yang tidak diizinkan.")
    return value.strip()


def parse_filters(payload: dict, *, allow_empty: bool = False) -> SearchFilters:
    if not isinstance(payload, dict):
        raise InvalidSearch("Filter harus berupa objek JSON.")
    allowed = set(SearchFilters.__dataclass_fields__)
    if set(payload) - allowed:
        raise UnsafeSearch("Filter memuat operasi atau field yang tidak diizinkan.")
    data = dict(payload)
    for key in ("keyword", "location"):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > 150:
            raise InvalidSearch("Kata kunci/lokasi tidak valid.")
        data[key] = value.strip()
    categories = data.get("categories", [])
    if (
        not isinstance(categories, list)
        or len(categories) > 20
        or any(
            not isinstance(c, str) or not c.strip() or len(c) > 100 for c in categories
        )
    ):
        raise InvalidSearch("Kategori tidak valid.")
    data["categories"] = tuple(dict.fromkeys(c.strip() for c in categories))
    for key in ("min_price", "max_price"):
        value = data.get(key)
        if value is not None and (type(value) is not int or not 0 <= value <= 10**12):
            raise InvalidSearch("Harga harus berupa bilangan bulat nonnegatif.")
    if (
        data.get("min_price") is not None
        and data.get("max_price") is not None
        and data["min_price"] > data["max_price"]
    ):
        raise InvalidSearch("Rentang harga terbalik.")
    if type(data.get("limit", 20)) is not int or not 1 <= data.get("limit", 20) <= 50:
        raise InvalidSearch("Batas hasil harus 1–50.")
    if type(data.get("in_stock", False)) is not bool:
        raise InvalidSearch("Filter stok harus boolean.")
    if data.get("sort", "newest") not in ("newest", "price_asc", "price_desc"):
        raise InvalidSearch("Urutan tidak didukung.")
    filters = SearchFilters(**data)
    if filters.is_empty() and not allow_empty:
        raise InvalidSearch(
            "Perjelas produk, lokasi, kategori, harga, atau stok yang dicari."
        )
    return filters
