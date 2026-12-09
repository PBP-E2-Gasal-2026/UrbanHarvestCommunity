"""Search orchestration; only database facts become user-visible product claims."""

from dataclasses import replace

from .exceptions import InvalidSearch, ProviderUnavailable
from .filters import (
    is_recommendation,
    normalize_category_filters,
    parse_filters,
    recommendation_defaults,
    validate_prompt,
)
from .marketplace import MarketplaceRepository
from .openrouter import INTENTS, OpenRouterClient
from .responses import CLARIFY_EMPTY, CLARIFY_UNCLEAR, compose


class SearchService:
    def __init__(self, repository=None, client=None):
        self.repository = repository or MarketplaceRepository()
        self.client = client or OpenRouterClient()

    def run(self, prompt):
        prompt = validate_prompt(prompt)
        category_slugs = self.repository.category_slugs()
        extraction = self.client.extract(prompt, category_slugs)
        if not isinstance(extraction, dict) or set(extraction) - {"intent"} != {
            "status",
            "filters",
            "clarification",
            "unsupported_conditions",
        }:
            raise InvalidSearch("Respons interpretasi tidak sesuai skema.")
        intent = extraction.get("intent", "search")
        if intent not in INTENTS:
            raise InvalidSearch("Jenis permintaan tidak valid.")
        if extraction["status"] not in (
            "search",
            "needs_clarification",
        ) or not isinstance(extraction["clarification"], str):
            raise InvalidSearch("Status interpretasi tidak valid.")
        unsupported = extraction["unsupported_conditions"]
        if (
            not isinstance(unsupported, list)
            or len(unsupported) > 20
            or any(not isinstance(x, str) or len(x) > 300 for x in unsupported)
        ):
            raise InvalidSearch("Kondisi pencarian tidak valid.")
        if extraction["status"] == "needs_clarification":
            return self._clarify({}, CLARIFY_UNCLEAR)
        recommend = is_recommendation(prompt, intent)
        # Unsupported conditions are reported, never silently applied or dropped.
        notes = ["unsupported"] if unsupported else []
        filters = normalize_category_filters(
            parse_filters(extraction["filters"], allow_empty=True), category_slugs
        )
        filters, category_note = self._known_categories(filters, category_slugs)
        notes += category_note
        implied_stock = recommend and not filters.in_stock
        filters = recommendation_defaults(prompt, filters, intent=intent)
        if filters.is_empty():
            return self._clarify({}, CLARIFY_UNCLEAR)
        filters, candidates, relax_notes = self._search_with_fallback(
            filters, implied_stock=implied_stock
        )
        if not candidates:
            return self._clarify(filters.to_dict(), CLARIFY_EMPTY)
        notes += relax_notes
        try:
            suggestions = self.client.suggest(prompt, filters, candidates)
            selected = self._ground(suggestions, candidates, filters)
            degraded = False
        except (InvalidSearch, ProviderUnavailable):
            selected = [(card, []) for card in candidates]
            degraded = True
        if filters.sort in ("price_asc", "price_desc"):
            # Price ordering comes from the database. Model ranking must neither
            # reorder it nor hide the cheapest/most expensive matching candidate.
            reasons_by_id = {card.id: reasons for card, reasons in selected}
            selected = [(card, reasons_by_id.get(card.id, [])) for card in candidates]
        if degraded:
            notes.append("degraded")
        return {
            "status": "succeeded",
            "filters": filters.to_dict(),
            "products": [c.to_dict() for c, _ in selected],
            "explanation": compose(
                prompt,
                filters,
                selected,
                recommend=recommend,
                notes=notes,
            ),
            "degraded": degraded,
        }

    @staticmethod
    def _known_categories(filters, category_slugs):
        """Drop categories the marketplace does not have instead of failing.

        A single unknown category with no keyword becomes the keyword, so
        "rempah" still searches product names when no such category exists.
        """
        known = set(category_slugs)
        kept = tuple(c for c in filters.categories if c in known)
        unknown = [c for c in filters.categories if c not in known]
        if not unknown:
            return filters, []
        if len(unknown) == 1 and not filters.keyword:
            keyword = " ".join(unknown[0].replace("-", " ").split())
            return replace(filters, categories=kept, keyword=keyword), [
                "unknown_category_keyword"
            ]
        return replace(filters, categories=kept), ["unknown_category"]

    def _search_with_fallback(self, filters, *, implied_stock):
        """Try the exact request first, then loosen only what the user did not ask.

        Price, location and explicit categories are never loosened. Keyword
        matching widens from the exact phrase to every word, and the stock
        filter is relaxed only when it was a recommendation default.
        """
        multiword = len(filters.keyword.split()) > 1
        attempts = [(filters, False, [])]
        if multiword:
            attempts.append((filters, True, ["loose_keyword"]))
        if implied_stock:
            notes = ["out_of_stock"] + (["loose_keyword"] if multiword else [])
            attempts.append((replace(filters, in_stock=False), multiword, notes))
        for attempt, match_all_words, notes in attempts:
            candidates = self.repository.search(
                attempt, match_all_words=match_all_words
            )
            if candidates:
                return attempt, candidates, notes
        return filters, [], []

    @staticmethod
    def _clarify(filters, explanation):
        return {
            "status": "needs_clarification",
            "filters": filters,
            "products": [],
            "explanation": explanation,
            "degraded": False,
        }

    def _ground(self, payload, candidates, filters):
        if not isinstance(payload, dict) or set(payload) != {"suggestions"}:
            raise InvalidSearch("Suggestion tidak valid.")
        suggestions = payload["suggestions"]
        if not isinstance(suggestions, list) or not 1 <= len(suggestions) <= len(
            candidates
        ):
            raise InvalidSearch("Suggestion tidak valid.")
        by_id = {c.id: c for c in candidates}
        selected, seen = [], set()
        for suggestion in suggestions:
            if not isinstance(suggestion, dict) or set(suggestion) != {"id", "reasons"}:
                raise InvalidSearch("Suggestion tidak valid.")
            ident, reasons = suggestion["id"], suggestion["reasons"]
            if (
                type(ident) is not int
                or ident not in by_id
                or ident in seen
                or not isinstance(reasons, list)
                or len(reasons) > 4
            ):
                raise InvalidSearch("Produk suggestion bukan kandidat yang valid.")
            card = by_id[ident]
            evidence = {
                "within_budget": (
                    filters.min_price is not None or filters.max_price is not None
                )
                and (filters.min_price is None or card.price >= filters.min_price)
                and (filters.max_price is None or card.price <= filters.max_price),
                "matches_location": bool(filters.location)
                and filters.location.casefold() in card.location.casefold(),
                "available": card.is_available and card.stock > 0,
                "matches_keyword": bool(filters.keyword)
                and all(
                    word in (card.name + " " + card.description).casefold()
                    for word in filters.keyword.casefold().split()
                ),
            }
            if any(
                not isinstance(reason, str) or not evidence.get(reason, False)
                for reason in reasons
            ):
                raise InvalidSearch("Alasan suggestion tidak didukung fakta produk.")
            seen.add(ident)
            selected.append((card, reasons))
        return selected
