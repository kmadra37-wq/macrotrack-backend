"""
Evidence-based food quality score (1-10).

Heuristic system inspired by the Nutri-Score, USDA dietary guidelines, and
NOVA processing classification. Honest and not overly positive — fries score
3-5, candy 1-2, soda 1, oranges 9.

INPUT: food dict with at minimum `name`. Optionally `calories`, `protein`,
`carbs`, `fat`, `fiber`, `sugar`, `sodium_mg`, plus an `ingredients_list`.

OUTPUT: { score, label, color, strengths[], weaknesses[], explanation }
"""
from __future__ import annotations
from typing import Dict, List, Tuple

# Tier 1: Almost always excellent (whole, minimally processed)
EXCELLENT_FOODS = {
    "apple", "banana", "orange", "strawberry", "blueberry", "raspberry",
    "broccoli", "spinach", "kale", "carrot", "tomato", "sweet potato",
    "salmon", "tuna", "egg", "chicken breast", "turkey breast", "tofu",
    "oats", "oatmeal", "quinoa", "brown rice", "lentils", "chickpeas",
    "greek yogurt", "cottage cheese", "almonds", "walnuts", "olive oil",
    "avocado", "asparagus", "cucumber", "kiwi", "pear", "watermelon",
    "shrimp", "cod", "tilapia", "edamame", "black beans",
}

# Tier 2: Generally good but mind portions / processing
GOOD_FOODS = {
    "milk", "yogurt", "cheese", "rice", "white rice", "pasta", "spaghetti",
    "whole wheat bread", "tortilla", "peanut butter", "almond butter",
    "ground beef", "ground turkey", "ground chicken", "pork chop",
    "hummus", "guacamole",
}

# Tier 3: Fair (mixed nutrition)
FAIR_FOODS = {
    "white bread", "bagel", "pancake", "waffle", "cereal", "granola",
    "muffin", "burrito", "sandwich", "pizza", "taco", "hamburger",
    "cheeseburger", "ham", "bacon",
}

# Tier 4: Poor
POOR_FOODS = {
    "french fries", "fries", "hot dog", "sausage", "potato chips", "chips",
    "ice cream", "donut", "cookie", "brownie", "cake", "pastry",
    "fried chicken", "chicken nuggets", "nugget", "mac and cheese",
    "macaroni and cheese", "ramen noodles", "instant noodles",
}

# Tier 5: Very poor
VERY_POOR_FOODS = {
    "soft drink", "coca cola", "diet coca cola", "pepsi cola", "sprite",
    "soda", "energy drink", "candy", "lollipop", "gummy", "chocolate bar",
    "candy bar", "skittles", "snickers", "twix", "m&m",
}

LABELS = [
    (9, "Excellent", "#10B981"),  # mint green
    (7, "Good",      "#3B82F6"),  # blue
    (5, "Fair",      "#F59E0B"),  # amber
    (3, "Poor",      "#F97316"),  # orange
    (1, "Very Poor", "#EF4444"),  # red
]


def _label_for(score: int) -> Tuple[str, str]:
    for thr, lbl, color in LABELS:
        if score >= thr:
            return lbl, color
    return "Very Poor", "#EF4444"


def _match_tier(name: str) -> int:
    """Return base score from name match against tier dictionaries (0 if no match)."""
    n = (name or "").lower().strip()
    if not n:
        return 0
    padded = f" {n} "

    def hit(group: set) -> bool:
        if n in group:
            return True
        for k in group:
            if f" {k} " in padded or padded.startswith(f"{k} ") or padded.endswith(f" {k}"):
                return True
        return False

    if hit(VERY_POOR_FOODS): return 2
    if hit(POOR_FOODS): return 4
    if hit(FAIR_FOODS): return 5
    if hit(GOOD_FOODS): return 7
    if hit(EXCELLENT_FOODS): return 9
    return 0


def score_food(food: Dict) -> Dict:
    name = str(food.get("name", "")).strip()
    cal = float(food.get("calories") or 0)         # per 100g typically
    p = float(food.get("protein") or 0)
    c = float(food.get("carbs") or 0)
    f = float(food.get("fat") or 0)
    fiber = float(food.get("fiber") or 0)
    sugar = float(food.get("sugar") or 0)
    sodium = float(food.get("sodium_mg") or 0)
    ingr = food.get("ingredients_list") or []

    strengths: List[str] = []
    weaknesses: List[str] = []

    # Start from tier match — falls back to neutral 6 if unknown food
    base = _match_tier(name)
    if base == 0:
        base = 6  # unknown food → neutral starting point

    score = float(base)

    # ---- Nutritional adjustments (per 100 g / per serving heuristics) ----
    # Protein density (g per 100 kcal). >5 = high, <2 = low.
    if cal > 50:
        prot_dens = (p / cal) * 100
        if prot_dens >= 6 and base >= 5:
            strengths.append("High-protein density")
            score += 0.5
        elif prot_dens < 2 and base <= 5:
            score -= 0.3

    # Fiber per 100 kcal
    if fiber >= 3:
        strengths.append(f"Fiber-rich ({fiber:.0f}g)")
        score += 0.5
    elif fiber == 0 and base <= 6 and c > 20:
        weaknesses.append("Low fiber")
        score -= 0.3

    # Added sugar (per 100 g)
    if sugar > 25:
        weaknesses.append(f"Very high sugar ({sugar:.0f}g)")
        score -= 1.5
    elif sugar > 12:
        weaknesses.append(f"High sugar ({sugar:.0f}g)")
        score -= 0.8

    # Sodium (per 100 g)
    if sodium > 800:
        weaknesses.append(f"Very high sodium ({sodium:.0f}mg)")
        score -= 1.2
    elif sodium > 400:
        weaknesses.append(f"High sodium ({sodium:.0f}mg)")
        score -= 0.6

    # Saturated fat proxy: total fat >25g/100g on a non-nut food
    if f > 25 and base <= 6 and "oil" not in name.lower() and "nut" not in name.lower():
        weaknesses.append(f"High fat ({f:.0f}g)")
        score -= 0.5

    # Ingredient list length (proxy for processing — more ingredients = more processed)
    if isinstance(ingr, list) and len(ingr) >= 8 and base >= 6:
        weaknesses.append("Many ingredients (more processed)")
        score -= 0.6
    if isinstance(ingr, list) and 1 <= len(ingr) <= 3 and base >= 7:
        strengths.append("Few simple ingredients")
        score += 0.3

    # Clamp 1-10
    final = max(1, min(10, round(score)))
    label, color = _label_for(final)

    # Auto-add tier strengths if we have none yet
    if not strengths:
        if final >= 9: strengths.append("Whole, nutrient-dense food")
        elif final >= 7: strengths.append("Solid nutritional choice")
        elif final >= 5: strengths.append("Acceptable in moderation")
    if not weaknesses:
        if final <= 4: weaknesses.append("Low nutritional value")
        elif final <= 6: weaknesses.append("Moderate nutritional value")

    explanation = _build_explanation(name, final, label, strengths, weaknesses)
    return {
        "score": final,
        "label": label,
        "color": color,
        "strengths": strengths[:3],
        "weaknesses": weaknesses[:3],
        "explanation": explanation,
    }


def _build_explanation(name: str, score: int, label: str, strengths: List[str], weaknesses: List[str]) -> str:
    bits = [f"{label} ({score}/10)."]
    if strengths:
        bits.append("✅ " + ", ".join(strengths[:2]) + ".")
    if weaknesses:
        bits.append("⚠️ " + ", ".join(weaknesses[:2]) + ".")
    return " ".join(bits)
