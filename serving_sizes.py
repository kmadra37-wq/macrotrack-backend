"""
Common-serving-size catalog for MyFitnessPal-style portion logging.

USDA returns macros per 100g. Users almost never want to log "100g of banana"
— they want "1 medium banana". This module maps cleaned food names to a list
of typical serving units with their gram-equivalent.

When the search ranker finds a candidate whose cleaned name matches one of
these keys (or is contained in a match), we attach `serving_sizes` to it.
The frontend then renders chips so the user can pick the right portion and
the macros recompute as `(grams / 100) * quantity * per_100g_value`.

To extend: add more entries to COMMON_SERVINGS. Keys are lowercase, normalized
(spaces, no punctuation). Values are a list of {label, grams} dicts ordered
from most-common to least-common.
"""

from __future__ import annotations

from typing import Dict, List, Optional

ServingSize = Dict[str, float]  # {"label": str, "grams": float}

# 100 g fallback (every food at minimum supports raw grams)
G100: ServingSize = {"label": "100 g", "grams": 100.0}


def _entry(*items: ServingSize) -> List[ServingSize]:
    return [*items, G100]


COMMON_SERVINGS: Dict[str, List[ServingSize]] = {
    # ---- Fruits ----
    "banana": _entry(
        {"label": "1 medium (118 g)", "grams": 118},
        {"label": "1 small (101 g)", "grams": 101},
        {"label": "1 large (136 g)", "grams": 136},
        {"label": "1 cup sliced (150 g)", "grams": 150},
    ),
    "apple": _entry(
        {"label": "1 medium (182 g)", "grams": 182},
        {"label": "1 small (149 g)", "grams": 149},
        {"label": "1 large (223 g)", "grams": 223},
        {"label": "1 cup sliced (109 g)", "grams": 109},
    ),
    "orange": _entry(
        {"label": "1 medium (131 g)", "grams": 131},
        {"label": "1 large (184 g)", "grams": 184},
    ),
    "strawberry": _entry(
        {"label": "1 cup (152 g)", "grams": 152},
        {"label": "1 large (18 g)", "grams": 18},
    ),
    "blueberry": _entry({"label": "1 cup (148 g)", "grams": 148}),
    "raspberry": _entry({"label": "1 cup (123 g)", "grams": 123}),
    "grape": _entry({"label": "1 cup (151 g)", "grams": 151}, {"label": "10 grapes (49 g)", "grams": 49}),
    "watermelon": _entry({"label": "1 cup diced (152 g)", "grams": 152}, {"label": "1 wedge (286 g)", "grams": 286}),
    "pineapple": _entry({"label": "1 cup chunks (165 g)", "grams": 165}),
    "mango": _entry({"label": "1 cup chunks (165 g)", "grams": 165}, {"label": "1 whole (336 g)", "grams": 336}),
    "peach": _entry({"label": "1 medium (150 g)", "grams": 150}),
    "pear": _entry({"label": "1 medium (178 g)", "grams": 178}),
    "kiwi": _entry({"label": "1 medium (69 g)", "grams": 69}),
    "avocado": _entry({"label": "½ medium (100 g)", "grams": 100}, {"label": "1 whole (200 g)", "grams": 200}),

    # ---- Vegetables ----
    "broccoli": _entry({"label": "1 cup chopped (91 g)", "grams": 91}),
    "carrot": _entry({"label": "1 medium (61 g)", "grams": 61}, {"label": "1 cup chopped (128 g)", "grams": 128}),
    "cucumber": _entry({"label": "1 cup sliced (104 g)", "grams": 104}),
    "lettuce": _entry({"label": "1 cup shredded (47 g)", "grams": 47}),
    "spinach": _entry({"label": "1 cup raw (30 g)", "grams": 30}, {"label": "1 cup cooked (180 g)", "grams": 180}),
    "kale": _entry({"label": "1 cup chopped (67 g)", "grams": 67}),
    "tomato": _entry({"label": "1 medium (123 g)", "grams": 123}, {"label": "1 cup chopped (180 g)", "grams": 180}),
    "potato": _entry({"label": "1 medium (213 g)", "grams": 213}, {"label": "1 small (170 g)", "grams": 170}),
    "sweet potato": _entry({"label": "1 medium (130 g)", "grams": 130}),
    "onion": _entry({"label": "1 medium (110 g)", "grams": 110}, {"label": "1 cup chopped (160 g)", "grams": 160}),
    "corn": _entry({"label": "1 cup kernels (165 g)", "grams": 165}, {"label": "1 ear (90 g)", "grams": 90}),

    # ---- Proteins ----
    "chicken breast": _entry(
        {"label": "1 breast (174 g)", "grams": 174},
        {"label": "3 oz cooked (85 g)", "grams": 85},
        {"label": "4 oz cooked (113 g)", "grams": 113},
    ),
    "chicken thigh": _entry({"label": "1 thigh (109 g)", "grams": 109}, {"label": "3 oz (85 g)", "grams": 85}),
    "ground beef": _entry({"label": "3 oz (85 g)", "grams": 85}, {"label": "4 oz (113 g)", "grams": 113}, {"label": "1 patty (113 g)", "grams": 113}),
    "ground turkey": _entry({"label": "3 oz (85 g)", "grams": 85}, {"label": "4 oz (113 g)", "grams": 113}),
    "ground chicken": _entry({"label": "3 oz (85 g)", "grams": 85}, {"label": "4 oz (113 g)", "grams": 113}),
    "salmon": _entry({"label": "1 fillet (170 g)", "grams": 170}, {"label": "3 oz (85 g)", "grams": 85}),
    "tuna": _entry({"label": "1 can drained (142 g)", "grams": 142}, {"label": "3 oz (85 g)", "grams": 85}),
    "shrimp": _entry({"label": "3 oz (85 g)", "grams": 85}, {"label": "1 jumbo shrimp (15 g)", "grams": 15}),
    "egg": _entry(
        {"label": "1 large (50 g)", "grams": 50},
        {"label": "1 medium (44 g)", "grams": 44},
        {"label": "1 extra large (56 g)", "grams": 56},
        {"label": "2 large (100 g)", "grams": 100},
    ),
    "egg white": _entry({"label": "1 large (33 g)", "grams": 33}, {"label": "1 cup (243 g)", "grams": 243}),
    "tofu": _entry({"label": "½ block (170 g)", "grams": 170}, {"label": "1 oz (28 g)", "grams": 28}),
    "bacon": _entry({"label": "1 strip (10 g)", "grams": 10}, {"label": "3 strips (30 g)", "grams": 30}),

    # ---- Dairy ----
    "milk": _entry({"label": "1 cup (244 g)", "grams": 244}, {"label": "1 tbsp (15 g)", "grams": 15}),
    "yogurt": _entry({"label": "1 container (170 g)", "grams": 170}, {"label": "1 cup (245 g)", "grams": 245}),
    "greek yogurt": _entry({"label": "1 container (170 g)", "grams": 170}, {"label": "1 cup (245 g)", "grams": 245}),
    "cheese": _entry({"label": "1 slice (28 g)", "grams": 28}, {"label": "1 oz (28 g)", "grams": 28}, {"label": "1 cup shredded (113 g)", "grams": 113}),
    "cheddar cheese": _entry({"label": "1 slice (28 g)", "grams": 28}, {"label": "1 cup shredded (113 g)", "grams": 113}),
    "mozzarella": _entry({"label": "1 oz (28 g)", "grams": 28}, {"label": "1 cup shredded (113 g)", "grams": 113}),
    "cottage cheese": _entry({"label": "½ cup (113 g)", "grams": 113}, {"label": "1 cup (226 g)", "grams": 226}),
    "butter": _entry({"label": "1 tbsp (14 g)", "grams": 14}, {"label": "1 pat (5 g)", "grams": 5}),

    # ---- Grains ----
    "rice": _entry(
        {"label": "1 cup cooked (158 g)", "grams": 158},
        {"label": "½ cup cooked (79 g)", "grams": 79},
        {"label": "¼ cup dry (45 g)", "grams": 45},
    ),
    "white rice": _entry({"label": "1 cup cooked (158 g)", "grams": 158}, {"label": "½ cup cooked (79 g)", "grams": 79}),
    "brown rice": _entry({"label": "1 cup cooked (195 g)", "grams": 195}, {"label": "½ cup cooked (98 g)", "grams": 98}),
    "quinoa": _entry({"label": "1 cup cooked (185 g)", "grams": 185}),
    "oats": _entry({"label": "½ cup dry (40 g)", "grams": 40}, {"label": "1 cup cooked (234 g)", "grams": 234}),
    "oatmeal": _entry({"label": "1 cup cooked (234 g)", "grams": 234}, {"label": "½ cup cooked (117 g)", "grams": 117}),
    "bread": _entry({"label": "1 slice (28 g)", "grams": 28}, {"label": "2 slices (56 g)", "grams": 56}),
    "white bread": _entry({"label": "1 slice (28 g)", "grams": 28}),
    "whole wheat bread": _entry({"label": "1 slice (28 g)", "grams": 28}),
    "bagel": _entry({"label": "1 medium (105 g)", "grams": 105}, {"label": "½ bagel (53 g)", "grams": 53}),
    "tortilla": _entry({"label": "1 medium (40 g)", "grams": 40}, {"label": "1 large (60 g)", "grams": 60}),
    "pasta": _entry({"label": "1 cup cooked (140 g)", "grams": 140}, {"label": "2 oz dry (57 g)", "grams": 57}),
    "spaghetti": _entry({"label": "1 cup cooked (140 g)", "grams": 140}),

    # ---- Nuts / fats ----
    "peanut butter": _entry(
        {"label": "1 tbsp (16 g)", "grams": 16},
        {"label": "2 tbsp (32 g)", "grams": 32},
    ),
    "almond butter": _entry({"label": "1 tbsp (16 g)", "grams": 16}, {"label": "2 tbsp (32 g)", "grams": 32}),
    "almonds": _entry({"label": "1 oz / 23 nuts (28 g)", "grams": 28}, {"label": "¼ cup (35 g)", "grams": 35}),
    "peanuts": _entry({"label": "1 oz (28 g)", "grams": 28}, {"label": "¼ cup (37 g)", "grams": 37}),
    "walnuts": _entry({"label": "1 oz / 14 halves (28 g)", "grams": 28}),
    "cashews": _entry({"label": "1 oz / 18 nuts (28 g)", "grams": 28}),
    "olive oil": _entry({"label": "1 tbsp (14 g)", "grams": 14}, {"label": "1 tsp (5 g)", "grams": 5}),

    # ---- Drinks ----
    "coffee": _entry({"label": "1 cup (237 g)", "grams": 237}, {"label": "1 mug (354 g)", "grams": 354}),
    "tea": _entry({"label": "1 cup (237 g)", "grams": 237}),
    "orange juice": _entry({"label": "1 cup (248 g)", "grams": 248}, {"label": "½ cup (124 g)", "grams": 124}),
    "apple juice": _entry({"label": "1 cup (248 g)", "grams": 248}),
    "soft drink": _entry({"label": "1 can (355 g)", "grams": 355}, {"label": "1 bottle (591 g)", "grams": 591}),
    "coca cola": _entry({"label": "1 can (355 g)", "grams": 355}, {"label": "1 bottle (591 g)", "grams": 591}),
    "beer": _entry({"label": "1 bottle (355 g)", "grams": 355}, {"label": "1 pint (473 g)", "grams": 473}),
    "wine": _entry({"label": "1 glass (147 g)", "grams": 147}),

    # ---- Snacks / treats ----
    "chocolate": _entry({"label": "1 square (10 g)", "grams": 10}, {"label": "1 bar (40 g)", "grams": 40}),
    "dark chocolate": _entry({"label": "1 square (10 g)", "grams": 10}, {"label": "1 bar (40 g)", "grams": 40}),
    "cookie": _entry({"label": "1 cookie (16 g)", "grams": 16}),
    "donut": _entry({"label": "1 donut (60 g)", "grams": 60}),
    "ice cream": _entry({"label": "½ cup (66 g)", "grams": 66}, {"label": "1 cup (132 g)", "grams": 132}, {"label": "1 scoop (66 g)", "grams": 66}),
    "popcorn": _entry({"label": "1 cup popped (8 g)", "grams": 8}, {"label": "3 cups (24 g)", "grams": 24}),
    "potato chips": _entry({"label": "1 oz (28 g)", "grams": 28}, {"label": "1 small bag (43 g)", "grams": 43}),

    # ---- Meals ----
    "pizza": _entry({"label": "1 slice (107 g)", "grams": 107}, {"label": "2 slices (214 g)", "grams": 214}),
    "hamburger": _entry({"label": "1 burger (250 g)", "grams": 250}),
    "cheeseburger": _entry({"label": "1 burger (260 g)", "grams": 260}),
    "hot dog": _entry({"label": "1 hot dog (98 g)", "grams": 98}),
    "french fries": _entry({"label": "1 medium serving (117 g)", "grams": 117}, {"label": "1 small (71 g)", "grams": 71}, {"label": "1 large (154 g)", "grams": 154}),
    "salad": _entry({"label": "1 cup (75 g)", "grams": 75}, {"label": "1 bowl (300 g)", "grams": 300}),
    "sandwich": _entry({"label": "1 sandwich (200 g)", "grams": 200}),
    "burrito": _entry({"label": "1 burrito (310 g)", "grams": 310}),
    "taco": _entry({"label": "1 taco (102 g)", "grams": 102}),
    "pancake": _entry({"label": "1 pancake (38 g)", "grams": 38}, {"label": "2 pancakes (76 g)", "grams": 76}),
    "waffle": _entry({"label": "1 waffle (38 g)", "grams": 38}),
    "macaroni and cheese": _entry({"label": "1 cup (227 g)", "grams": 227}),
}


def get_servings_for(name: str) -> Optional[List[ServingSize]]:
    """Return serving-size list for a cleaned food name, or None if no match.

    Match strategy:
      1. Exact lowercase match
      2. Whole-word containment (e.g. "Apple, raw" contains "apple")
      3. Any key whose every token appears in the name (e.g. "chicken breast"
         matches "boneless skinless chicken breast")
    """
    if not name:
        return None
    n = name.lower().strip()

    if n in COMMON_SERVINGS:
        return COMMON_SERVINGS[n]

    # Whole-word containment
    padded = f" {n} "
    for key, sizes in COMMON_SERVINGS.items():
        if f" {key} " in padded:
            return sizes

    # Multi-token "all tokens present"
    name_tokens = set(n.replace(",", " ").split())
    best_key: Optional[str] = None
    best_len = 0
    for key in COMMON_SERVINGS:
        toks = key.split()
        if len(toks) < 2:
            continue
        if all(t in name_tokens for t in toks) and len(toks) > best_len:
            best_key = key
            best_len = len(toks)
    if best_key:
        return COMMON_SERVINGS[best_key]

    return None


def default_serving_label(name: str) -> str:
    """Convenience: first label for a food, or '100 g' fallback."""
    s = get_servings_for(name)
    return s[0]["label"] if s else "100 g"
