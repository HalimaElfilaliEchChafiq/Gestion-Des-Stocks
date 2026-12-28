"""Answers the common questions without a language model.

Each function has key phrases. The question goes to the function with the best match, and the
arguments are read with simple patterns. This keeps the assistant useful on a computer without a
graphics card, and it is the baseline that a language model has to beat in the evaluation.
"""

import re
from typing import Any

from django.contrib.auth import get_user_model

from inventory.assistant.providers import Call
from inventory.assistant.tools import plain
from inventory.models import Category, Product, Supplier, Warehouse

WRITES = re.compile(
    r"\b(delete|remove|add|create|change|update|set|edit|cancel|send|receive|sell|transfer|move"
    r"|adjust|rename|import|approve)\b"
)
QUESTION_START = re.compile(
    r"^(what|which|who|when|how|where|why|show|list|is|are|do|does|did|give|tell)\b"
)
RULES: tuple[tuple[str, str], ...] = (
    (r"run(s|ning)? out|shortage|stock.?outs?|at risk|will be empty|are empty|to be empty", "products_running_out"),
    (r"(should|must|need to|to) (i |we )?(re)?order|reorder|replenish|order today|need to buy|today's orders", "reorder_suggestions"),
    (r"too much|excess|overstock|dead stock|slow.?moving|sleep", "excess_stock"),
    (r"best.?sell|top.?sell|sell(s)? (the )?(best|most|least|worst)|worst.?sell|most sold|sold the (most|least)|top \d+ products", "best_sellers"),
    (r"forecast|expected demand|will (we|it) sell|demand for .* (next|coming)", "demand_forecast"),
    (r"purchase orders?|orders? (is|are) late|late (orders?|deliver)|open orders?|draft orders?|on (its|the) way|waiting for delivery", "purchase_orders"),
    (r"worth|value|money (is )?(tied|in)|most money", "stock_value"),
    (r"\b(class|classes)\b|\babc\b|\bxyz\b|most important|products in [abc]", "product_classes"),
    (r"unusual|strange|anomal|suspicious|abnormal", "unusual_movements"),
    (r"suppliers?|lead time|delivers? fast", "suppliers"),
    (r"movements?|transfers?|receipts?|adjustments?|corrections?|who (last )?(sold|received|recorded|moved)|did .* record", "recent_movements"),
    (r"(did|have) we (sell|sold)|sales of|sold|went out", "sales_of_product"),
    (r"how many|in stock|stock of|do we have|left|on hand|last\b|where is", "stock_of_product"),
)  # fmt: skip
MIN_SHARED_WORDS = 2
KINDS = ("receipt", "sale", "issue", "transfer", "adjustment", "return")
KIND_WORDS = {"correction": "adjustment", "received": "receipt", "sold": "sale"}
# Class letters are written in capitals: "by" is a word, "BY" is a class.
CLASS = re.compile(r"\b([ABC])([XYZ])?\b")
SKU = re.compile(r"\b[a-z]{3}-[a-z]\d{2,4}\b", re.IGNORECASE)


def wants_a_change(question: str) -> bool:
    """True for a request such as "delete this product"."""
    text = plain(question)
    first = re.sub(r"^(please|can you|could you|i want to|i want you to)\s+", "", text)
    return bool(WRITES.match(first)) and not QUESTION_START.match(text)


def _days(text: str) -> int | None:
    if match := re.search(r"(\d+|two|three|four|six)\s*(day|week|month)", text):
        words = {"two": 2, "three": 3, "four": 4, "six": 6}
        number = words.get(match[1]) or int(match[1])
        return number * {"day": 1, "week": 7, "month": 30}[match[2]]
    for phrase, days in (("week", 7), ("month", 30), ("quarter", 90), ("year", 365), ("today", 1)):
        if re.search(rf"\b{phrase}\b", text):
            return days
    return None


def _person(text: str) -> str | None:
    for user in get_user_model().objects.filter(is_active=True):
        if (name := user.get_full_name()) and plain(name) in text:
            return str(name)
    return None


def _mentioned(text: str, model: Any) -> str | None:
    for item in model.objects.all():
        name = plain(item.name)
        if name in text or name.split()[0] in re.findall(r"\w+", text):
            return str(item.name)
    return None


def _words(text: str) -> set[str]:
    return {word.removesuffix("s") for word in re.findall(r"\w+", plain(text))}


def _product(question: str) -> str | None:
    if match := SKU.search(question):
        return match[0].upper()
    asked = _words(question)
    names = Product.objects.filter(is_active=True).values_list("name", "sku")
    shared = {sku: len(asked & _words(name)) for name, sku in names}
    best = max(shared.values(), default=0)
    found = [sku for sku, number in shared.items() if number == best]
    # One word such as "oil" is not enough, and two products with the same words are a guess.
    return found[0] if best >= MIN_SHARED_WORDS and len(found) == 1 else None


def match(question: str) -> Call | None:
    """Function and arguments for a question, or None when nothing fits."""
    text = plain(question)
    name = next((tool for pattern, tool in RULES if re.search(pattern, text)), None)
    product, days = _product(question), _days(text)
    if name is None and CLASS.search(question):
        name = "product_classes"
    if name is None:
        return Call("stock_of_product", {"product": product}) if product else None
    given: dict[str, Any] = {}
    if name in {"stock_of_product", "sales_of_product", "demand_forecast"}:
        if product is None:
            return None
        given["product"] = product
    if name in {
        "products_running_out", "reorder_suggestions", "excess_stock", "best_sellers",
        "recent_movements", "stock_value",
    }:  # fmt: skip
        given["warehouse"] = _mentioned(text, Warehouse)
    if name in {"reorder_suggestions", "purchase_orders", "suppliers"}:
        given["supplier"] = _mentioned(text, Supplier)
    if name in {
        "products_running_out", "best_sellers", "sales_of_product", "demand_forecast",
        "recent_movements",
    }:  # fmt: skip
        given["days"] = days
    if name == "best_sellers":
        given["category"] = _mentioned(text, Category)
        given["by"] = "revenue" if "revenue" in text else None
        given["order"] = "worst" if re.search(r"worst|least", text) else None
    if name == "recent_movements":
        given["product"] = product
        given["kind"] = next((kind for kind in KINDS if kind in text), None)
        given["kind"] = given["kind"] or next(
            (kind for word, kind in KIND_WORDS.items() if word in text), None
        )
        given["person"] = _person(text)
    if name == "purchase_orders":
        given["status"] = next(
            (s for s in ("late", "draft", "cancelled", "received") if s in text), None
        )
    if name == "stock_value":
        given["group_by"] = next((g for g in ("category", "supplier") if g in text), None)
    if name == "product_classes" and (letters := CLASS.search(question)):
        given |= {"abc": letters[1].upper(), "xyz": (letters[2] or "").upper()}
    return Call(name, {key: value for key, value in given.items() if value})
