"""
Food search & ranking layer (MyFitnessPal-style)
================================================
Layered on top of USDA FoodData Central + Open Food Facts.

Pipeline:
    1. Normalize the query (lowercase, strip, collapse spaces)
    2. Expand synonyms ("fries" -> "french fries", "pop" -> "soft drink")
    3. Apply typo-correction against a curated common-foods dictionary
       (so "aple" can find "apple")
    4. Fan-out fetch USDA (Foundation + SR Legacy + Survey + Branded) and
       Open Food Facts (branded supplement)
    5. Clean each raw name (Title-case, strip ", NFS", strip trailing brand
       junk like "UPC: 123456" or ", GTIN: ...")
    6. Score every candidate with a dedicated `score_food` function
    7. Sort, slice, return top N

The popularity boost is supplied by the caller (server.py reads counts from
Mongo `food_popularity` collection and passes them in as a dict).

This module is intentionally pure-Python and has no DB dependency so it can
be unit-tested in isolation.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx
from rapidfuzz import fuzz, process

from serving_sizes import get_servings_for

# ---------------------------------------------------------------------------
# 1. Synonyms — easy to extend over time
# ---------------------------------------------------------------------------
# Keys are what the user types; values are the canonical search term.
SYNONYMS: Dict[str, str] = {
    "fries": "french fries",
    "chips": "potato chips",
    "soda": "soft drink",
    "pop": "soft drink",
    "coke": "coca cola",
    "diet coke": "diet coca cola",
    "pepsi": "pepsi cola",
    "sprite": "sprite lemon lime soda",
    "gatorade": "gatorade sports drink",
    "oj": "orange juice",
    "pb": "peanut butter",
    "pbj": "peanut butter and jelly sandwich",
    "mac and cheese": "macaroni and cheese",
    "mac n cheese": "macaroni and cheese",
    "mac & cheese": "macaroni and cheese",
    "ice cream": "ice cream",
    "icecream": "ice cream",
    "ramen": "ramen noodles",
    "spag": "spaghetti",
    "spag bol": "spaghetti bolognese",
    "burger": "hamburger",
    "cheeseburger": "cheeseburger",
    "veggies": "vegetables",
    "veggie": "vegetable",
    "tomatoes": "tomato",
    "potatoes": "potato",
    "egg": "egg",
    "eggs": "egg",
}

# ---------------------------------------------------------------------------
# 2. Common foods — heavily weighted ranking boost + typo-correction corpus
# ---------------------------------------------------------------------------
COMMON_FOODS: List[str] = [
    # Fruits
    "apple", "banana", "orange", "strawberry", "blueberry", "raspberry",
    "grape", "watermelon", "pineapple", "mango", "peach", "pear", "cherry",
    "kiwi", "lemon", "lime", "avocado", "plum", "apricot", "pomegranate",
    # Veg
    "broccoli", "carrot", "cucumber", "lettuce", "spinach", "kale", "tomato",
    "potato", "sweet potato", "onion", "garlic", "pepper", "bell pepper",
    "corn", "peas", "green beans", "asparagus", "zucchini", "mushroom",
    # Proteins
    "chicken breast", "chicken thigh", "chicken wing", "ground chicken",
    "ground beef", "beef steak", "salmon", "tuna", "shrimp", "tilapia",
    "cod", "egg", "egg white", "tofu", "tempeh", "turkey breast",
    "ground turkey", "bacon", "ham", "sausage", "pork chop",
    # Dairy
    "milk", "whole milk", "skim milk", "almond milk", "oat milk", "soy milk",
    "yogurt", "greek yogurt", "cheese", "cheddar cheese", "mozzarella",
    "cottage cheese", "butter", "cream cheese",
    # Grains
    "rice", "white rice", "brown rice", "jasmine rice", "basmati rice",
    "quinoa", "oats", "oatmeal", "bread", "white bread", "whole wheat bread",
    "bagel", "tortilla", "pasta", "spaghetti", "macaroni", "noodles",
    "cereal", "granola",
    # Nuts / fats
    "peanut butter", "almond butter", "almonds", "peanuts", "walnuts",
    "cashews", "pecans", "olive oil", "coconut oil", "avocado oil",
    # Drinks
    "coffee", "tea", "green tea", "water", "orange juice", "apple juice",
    "soft drink", "coca cola", "diet coca cola", "pepsi cola", "sprite",
    "gatorade sports drink", "beer", "wine", "red wine", "white wine",
    # Snacks / treats
    "chocolate", "dark chocolate", "milk chocolate", "candy", "cookie",
    "brownie", "donut", "ice cream", "popcorn", "potato chips", "pretzels",
    "crackers",
    # Meals
    "pizza", "hamburger", "cheeseburger", "hot dog", "french fries",
    "salad", "caesar salad", "sandwich", "burrito", "taco", "sushi",
    "ramen noodles", "fried rice", "pad thai", "lasagna", "macaroni and cheese",
    "pancake", "waffle", "omelet", "scrambled eggs", "smoothie",
    "protein shake", "protein bar", "energy bar",
]

_COMMON_FOODS_LOWER = [f.lower() for f in COMMON_FOODS]

# ---------------------------------------------------------------------------
# 3. Name cleaning
# ---------------------------------------------------------------------------
_NFS_SUFFIXES = [
    ", NFS", ", NS AS TO FAT", ", NS AS TO TYPE", ", N.F.S.", ", NS",
    ", RAW", ", COOKED", "(INCLUDING FROM RESTAURANT)",
    " UPC: ", " GTIN: ",
]
_TRIM_RE = re.compile(r"\s+")


def clean_name(raw: str) -> str:
    if not raw:
        return ""
    s = raw.strip()
    # Strip trailing UPC/GTIN noise & parenthetical regulatory tags
    for marker in _NFS_SUFFIXES:
        idx = s.upper().find(marker.upper())
        if idx > 0:
            s = s[:idx]
    s = s.rstrip(",")
    # Convert ALL-CAPS to Title Case but leave normal-cased text alone
    letters = [c for c in s if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        # capitalize each word but keep small words ("and", "with", "in") lower
        small = {"and", "with", "in", "of", "or", "for", "the", "a", "an", "on"}
        words = s.lower().split()
        s = " ".join(w if (i > 0 and w in small) else w.capitalize() for i, w in enumerate(words))
    s = _TRIM_RE.sub(" ", s).strip()
    return s


# ---------------------------------------------------------------------------
# 4. Query normalization, synonyms, typo correction
# ---------------------------------------------------------------------------
def normalize_query(q: str) -> str:
    return _TRIM_RE.sub(" ", (q or "").strip().lower())


def expand_synonym(q: str) -> str:
    """Replace the query with its canonical synonym if one exists."""
    n = normalize_query(q)
    if n in SYNONYMS:
        return SYNONYMS[n]
    # Also handle the case where the query *contains* a synonym keyword
    # (e.g. "large fries" -> "large french fries")
    for k, v in SYNONYMS.items():
        if k == n:
            continue
        # whole-word substitution only
        pattern = rf"\b{re.escape(k)}\b"
        if re.search(pattern, n):
            return re.sub(pattern, v, n)
    return n


def typo_correct(q: str, threshold: int = 82) -> Optional[str]:
    """Return a corrected query if the input looks like a typo for a common food.

    Uses RapidFuzz against COMMON_FOODS. Returns None when no good match found.
    """
    n = normalize_query(q)
    if not n or len(n) < 3:
        return None
    # If query already exactly matches a common food, no correction needed
    if n in _COMMON_FOODS_LOWER:
        return None
    match = process.extractOne(n, _COMMON_FOODS_LOWER, scorer=fuzz.WRatio)
    if not match:
        return None
    cand, score, _ = match
    if score >= threshold and cand != n:
        return cand
    return None


# ---------------------------------------------------------------------------
# 5. USDA / Open Food Facts fetchers
# ---------------------------------------------------------------------------
_NUTRIENT_IDS = {1008: "calories", 1003: "protein", 1005: "carbs", 1004: "fat"}

# USDA data types — Foundation/SR Legacy/Survey are generic; Branded are products.
_USDA_GENERIC_TYPES = {"Foundation", "SR Legacy", "Survey (FNDDS)"}


def _usda_macros(food: dict) -> dict:
    out = {"calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0}
    for n in food.get("foodNutrients", []) or []:
        nid = n.get("nutrientId") or (n.get("nutrient") or {}).get("id")
        key = _NUTRIENT_IDS.get(nid)
        if not key:
            continue
        v = n.get("value")
        if v is None:
            v = n.get("amount")
        try:
            out[key] = float(v or 0)
        except Exception:
            pass
    return out


async def _fetch_usda(query: str, api_key: str, page_size: int = 50) -> List[dict]:
    """Fetch USDA results. We ask for a wider page so the ranker has more to work with.

    NOTE: We deliberately do NOT pass `dataType` here — USDA returns a flaky 400
    for certain query/dataType combos. Our scorer reads the per-item `dataType`
    field and applies the generic-vs-branded preference there instead.
    """
    results: List[dict] = []
    try:
        async with httpx.AsyncClient(timeout=10.0) as hc:
            r = await hc.get(
                "https://api.nal.usda.gov/fdc/v1/foods/search",
                params={
                    "query": query,
                    "pageSize": page_size,
                    "api_key": api_key,
                },
                headers={"User-Agent": "MacroTrackAI/1.0"},
            )
        if r.status_code != 200:
            return []
        try:
            data = r.json()
        except Exception:
            data = {}
        for f in (data.get("foods") or []):
            macros = _usda_macros(f)
            if macros["calories"] <= 0 and macros["protein"] <= 0:
                continue
            raw_name = (f.get("description") or "").strip()
            if not raw_name:
                continue
            results.append({
                "code": f"fdc:{f.get('fdcId')}",
                "raw_name": raw_name,
                "name": clean_name(raw_name),
                "brand": f.get("brandOwner") or f.get("brandName") or None,
                "calories": macros["calories"],
                "protein": macros["protein"],
                "carbs": macros["carbs"],
                "fat": macros["fat"],
                "serving_size": 100.0,
                "serving_unit": "g",
                "image_url": None,
                "source": "usda",
                "data_type": f.get("dataType") or "",
            })
    except Exception:
        pass
    return results


async def _fetch_off(query: str, page_size: int = 25) -> List[dict]:
    results: List[dict] = []
    try:
        async with httpx.AsyncClient(timeout=8.0) as hc:
            r = await hc.get(
                "https://world.openfoodfacts.org/cgi/search.pl",
                params={
                    "search_terms": query,
                    "search_simple": 1,
                    "action": "process",
                    "json": 1,
                    "page_size": page_size,
                    "fields": "code,product_name,brands,nutriments,image_small_url",
                },
                headers={"User-Agent": "MacroTrackAI/1.0"},
            )
        if r.status_code != 200:
            return []
        try:
            data = r.json()
        except Exception:
            data = {}
        for p in (data.get("products") or []):
            n = p.get("nutriments", {}) or {}
            name = (p.get("product_name") or "").strip()
            if not name:
                continue
            cal = float(n.get("energy-kcal_100g") or n.get("energy-kcal") or 0)
            if cal <= 0:
                continue
            results.append({
                "code": p.get("code"),
                "raw_name": name,
                "name": clean_name(name),
                "brand": p.get("brands") or None,
                "calories": cal,
                "protein": float(n.get("proteins_100g") or 0),
                "carbs": float(n.get("carbohydrates_100g") or 0),
                "fat": float(n.get("fat_100g") or 0),
                "serving_size": 100.0,
                "serving_unit": "g",
                "image_url": p.get("image_small_url") or None,
                "source": "openfoodfacts",
                "data_type": "Branded",
            })
    except Exception:
        pass
    return results


# ---------------------------------------------------------------------------
# 6. Ranking / scoring
# ---------------------------------------------------------------------------
def score_food(
    item: dict,
    query: str,
    popularity: Optional[Dict[str, int]] = None,
) -> float:
    """Return a score; higher = more relevant.

    Components (additive):
      - Exact match           : +1000
      - Starts with query     : +400
      - Whole-word containment: +250
      - Partial substring     : +120
      - Generic (non-branded) : +180
      - USDA Foundation/SR    : +120 (generic data type)
      - Common-food boost     : +220
      - Fuzzy similarity      : up to +200 (token_set_ratio scaled)
      - Popularity            : up to +300 (log-scaled hits)
      - Branded penalty when q has no brand-y keywords : -60
      - Length penalty (very long names usually mixed) : -1 per char over 35
    """
    name = (item.get("name") or "").lower()
    if not name:
        return 0.0
    q = normalize_query(query)
    if not q:
        return 0.0

    score = 0.0

    # --- Lexical matching ---
    if name == q:
        score += 1000
    elif name.startswith(q + " ") or name.startswith(q + ","):
        score += 500
    elif name.startswith(q + "s") or name.startswith(q + "s,") or name.startswith(q + "s "):
        # plural-tolerant exact match: "Eggs, Grade A..." for query "egg"
        score += 700
    elif name.startswith(q):
        score += 400

    # whole-word containment
    padded = f" {name} "
    if f" {q} " in padded:
        score += 250
    elif q in name:
        score += 120

    # token containment: every query token must appear somewhere
    q_tokens = [t for t in re.split(r"\W+", q) if t]
    name_tokens = set(re.split(r"\W+", name))
    matched_tokens = sum(1 for t in q_tokens if t in name_tokens)
    if q_tokens:
        score += 80 * (matched_tokens / len(q_tokens))

    # --- Source / data-type weighting ---
    data_type = item.get("data_type") or ""
    is_branded = bool(item.get("brand")) or data_type == "Branded"
    if not is_branded:
        score += 220
    if data_type == "Foundation":
        # Foundation = USDA's gold-standard whole-food entries (e.g. "Eggs, Grade A, Large").
        # Strongly prefer these over Branded for short queries like "egg" or "milk".
        score += 500
    elif data_type in {"SR Legacy", "Survey (FNDDS)"}:
        score += 180

    # --- Common-foods boost ---
    if name in _COMMON_FOODS_LOWER:
        score += 220
    else:
        # partial common-food boost when one of the common foods is contained
        for cf in _COMMON_FOODS_LOWER:
            if cf == q and cf in name:
                score += 100
                break

    # --- Fuzzy similarity (helps when names use synonyms / re-ordered tokens) ---
    fuzzy = fuzz.token_set_ratio(q, name)  # 0-100
    score += fuzzy * 2  # up to +200

    # --- Popularity (log-scaled, persistent across sessions) ---
    if popularity:
        hits = popularity.get(name, 0)
        if hits > 0:
            # log10(1+hits)*120 => 1 hit ~36, 10 hits ~125, 100 hits ~241, 1000 ~360 (capped)
            import math
            score += min(300.0, math.log10(1 + hits) * 120)

    # --- Penalties ---
    if is_branded and not any(t in name for t in q_tokens):
        score -= 60
    if len(name) > 35:
        score -= (len(name) - 35) * 1.0

    return score


# ---------------------------------------------------------------------------
# 7. Top-level orchestrator
# ---------------------------------------------------------------------------
async def search_foods(
    query: str,
    usda_api_key: str,
    page_size: int = 20,
    popularity: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """Public entry point used by the FastAPI endpoint.

    Returns:
        {
            "results": [...top N cleaned + scored items...],
            "query": original,
            "effective_query": query actually sent to USDA,
            "corrected_from": original if a typo correction was applied else None,
        }
    """
    q = normalize_query(query)
    if len(q) < 2:
        return {"results": [], "query": query, "effective_query": q, "corrected_from": None}

    # Synonyms first (canonical form)
    effective = expand_synonym(q)

    # Typo correction — only if synonym expansion didn't already change things
    corrected_from = None
    if effective == q:
        suggestion = typo_correct(q)
        if suggestion and suggestion != q:
            corrected_from = q
            effective = suggestion

    # Fetch from both sources in parallel-ish (sequential is fine, both are quick)
    usda_items = await _fetch_usda(effective, usda_api_key, page_size=50)
    off_items: List[dict] = []
    # Always supplement with Open Food Facts when the query (or its synonym) looks
    # brand-y — e.g. "coke" -> "coca cola", "sprite", "oreo", any digit-containing
    # SKU. Otherwise only call OFF if USDA was thin.
    BRAND_HINTS = {"coca cola", "diet coca cola", "pepsi cola", "sprite",
                   "gatorade sports drink", "oreo", "doritos", "kitkat",
                   "kit kat", "snickers", "twix", "m&m", "lays", "cheetos"}
    needs_off = (
        len(usda_items) < 15
        or any(ch.isdigit() for ch in effective)
        or effective in BRAND_HINTS
        or effective != q  # synonym was applied — likely brand mapping
    )
    if needs_off:
        off_items = await _fetch_off(effective, page_size=20)

    # De-duplicate by cleaned name + brand
    seen: set = set()
    merged: List[dict] = []
    for item in (usda_items + off_items):
        key = ((item.get("name") or "").lower(), (item.get("brand") or "").lower())
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)

    # Score & sort
    for it in merged:
        it["_score"] = score_food(it, effective, popularity=popularity)
    merged.sort(key=lambda x: x["_score"], reverse=True)

    top = merged[:page_size]
    # Drop internal fields before returning, attach serving sizes when known
    for it in top:
        it.pop("_score", None)
        it.pop("raw_name", None)
        it.pop("data_type", None)
        ss = get_servings_for(it.get("name", ""))
        if ss:
            it["serving_sizes"] = ss
            # Surface the default serving in the calorie subtitle so the list UI
            # can show "1 medium banana • 105 kcal" style.
            default = ss[0]
            base_cal = float(it.get("calories") or 0)  # per 100 g
            it["default_serving_label"] = default["label"]
            it["default_serving_grams"] = default["grams"]
            it["default_serving_calories"] = round(base_cal * (default["grams"] / 100.0))

    return {
        "results": top,
        "query": query,
        "effective_query": effective,
        "corrected_from": corrected_from,
    }
