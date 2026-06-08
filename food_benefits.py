"""
Real, research-backed food benefits — cartoon-style one-liners that surface
on the meal/dashboard when a known food is logged.

Each entry is a list of 2-4 short, fun, EVIDENCE-BASED benefit phrases.
Keep them snappy (≤45 chars each) so they fit as chips in the UI.
"""

from __future__ import annotations
from typing import Dict, List, Optional

FOOD_BENEFITS: Dict[str, List[str]] = {
    # ---- Fruits ----
    "banana": ["🍌 Potassium fights bloating", "💪 Pre-workout energy", "😌 Mood-boost B6"],
    "apple": ["🍎 Fiber keeps you full", "❤️ Heart-friendly polyphenols", "🦷 Cleans teeth naturally"],
    "orange": ["🍊 Immune-boosting vitamin C", "💧 96% hydrating", "✨ Skin-friendly antioxidants"],
    "strawberry": ["🍓 More vit C than oranges (g/g)", "🧠 Brain-protective flavonoids", "💗 Heart-healthy"],
    "blueberry": ["🫐 #1 antioxidant fruit", "🧠 Memory-boosting", "👁 Eye-protecting"],
    "raspberry": ["🍇 Fiber-packed", "🦠 Anti-inflammatory ellagic acid", "💗 Heart-healthy"],
    "grape": ["🍇 Resveratrol — heart-protective", "💪 Quick energy", "🧠 Brain-friendly"],
    "watermelon": ["🍉 92% water — hydration hero", "💪 Lycopene for muscle recovery", "❤️ Heart-friendly"],
    "pineapple": ["🍍 Bromelain aids digestion", "🦠 Anti-inflammatory", "💪 Recovery booster"],
    "mango": ["🥭 Vit A for skin & eyes", "💪 Pre-workout carbs", "✨ Glow-boosting C"],
    "avocado": ["🥑 Healthy fats keep you full", "❤️ Lowers bad cholesterol", "🧠 Brain fuel"],
    "kiwi": ["🥝 More vit C than oranges", "😴 Helps you sleep", "🦠 Immune booster"],
    # ---- Vegetables ----
    "broccoli": ["🥦 Sulforaphane — anti-cancer", "💪 Surprising protein for veg", "🦴 Vit K builds bone"],
    "spinach": ["🥬 Iron for energy", "💪 Strength-boosting nitrates", "👁 Eye-friendly lutein"],
    "kale": ["🥬 Vitamin K champion", "🦠 Anti-inflammatory", "❤️ Lowers cholesterol"],
    "carrot": ["🥕 Beta-carotene for vision", "😋 Crunchy fiber", "✨ Skin glow"],
    "tomato": ["🍅 Lycopene fights inflammation", "❤️ Heart-protective", "✨ Sun-protective skin boost"],
    "sweet potato": ["🍠 Slow carbs — steady energy", "👁 Vit A for vision", "🦠 Antioxidant powerhouse"],
    # ---- Proteins ----
    "egg": ["🥚 Complete protein — all 9 aminos", "🧠 Choline boosts memory", "💪 Muscle-building"],
    "chicken breast": ["🍗 31g protein per 100g", "💪 Muscle recovery hero", "🔥 Low fat lean fuel"],
    "salmon": ["🐟 Omega-3s for brain & heart", "💪 High-quality protein", "✨ Glowing skin"],
    "tuna": ["🐟 Lean omega-3 protein", "🧠 Brain-friendly DHA", "💪 Muscle fuel"],
    "shrimp": ["🦐 Low-cal, high-protein", "💪 Selenium for recovery", "🧠 B12 for energy"],
    "tofu": ["🌱 Plant-based complete protein", "💪 Muscle-building", "❤️ Heart-friendly"],
    "ground beef": ["🥩 Iron + B12 powerhouse", "💪 Creatine for strength", "🔥 Satiating protein"],
    "turkey breast": ["🦃 Lean clean protein", "😴 Tryptophan calms you", "💪 Muscle-building"],
    # ---- Dairy ----
    "milk": ["🥛 Bone-building calcium", "💪 Whey + casein protein", "😴 Sleep-friendly tryptophan"],
    "greek yogurt": ["💪 ~17g protein per cup", "🦠 Gut-friendly probiotics", "🦴 Strong bones"],
    "yogurt": ["🦠 Probiotics for gut health", "🦴 Calcium for bones", "💪 Easy-digest protein"],
    "cheese": ["🧀 Calcium for bones", "💪 Quick protein", "✨ Vit B12"],
    "cottage cheese": ["💪 Slow-digesting casein", "🦴 Bone-friendly", "😴 Great before bed"],
    # ---- Grains ----
    "oats": ["🌾 Beta-glucan lowers cholesterol", "💪 Slow energy release", "😋 Keeps you full"],
    "oatmeal": ["🌾 Heart-protective beta-glucan", "💪 Steady morning energy", "😋 Long-lasting fullness"],
    "rice": ["🍚 Easy clean carbs", "💪 Quick workout fuel", "😋 Gentle on stomach"],
    "brown rice": ["🌾 Fiber + B vitamins", "💪 Slow-burn energy", "🦠 Manganese for bones"],
    "quinoa": ["🌾 Complete plant protein", "💪 All 9 essential aminos", "🦴 Magnesium-rich"],
    "whole wheat bread": ["🌾 Fiber for digestion", "💪 Steady energy", "🦠 B vitamins"],
    # ---- Nuts ----
    "peanut butter": ["🥜 Healthy fats + protein", "💪 Keeps you full for hours", "🦴 Magnesium for muscle"],
    "almonds": ["🥜 Vit E for skin", "❤️ Lowers bad cholesterol", "💪 Magnesium-rich"],
    "walnuts": ["🥜 Plant omega-3s", "🧠 Brain-shape, brain-friendly", "❤️ Heart-protective"],
    # ---- Drinks ----
    "coffee": ["☕ Focus-boosting caffeine", "🦠 Antioxidant-rich", "💪 Pre-workout edge"],
    "green tea": ["🍵 EGCG fat-burner", "🧠 L-theanine calm focus", "🦠 Antioxidant powerhouse"],
    "water": ["💧 Hydration = energy", "🧠 Sharpens focus", "✨ Skin-friendly"],
    # ---- Meals ----
    "chicken rice bowl": ["💪 Balanced muscle meal", "🔥 Lean protein + steady carbs", "😋 Satisfying"],
    "salad": ["🥗 Fiber-packed", "💧 Hydrating", "🦠 Loaded with antioxidants"],
    "smoothie": ["🥤 Easy nutrient hit", "💪 Quick recovery", "💧 Hydrating"],
    "protein shake": ["💪 Fast muscle recovery", "🔥 High protein, low cal", "😋 Easy on the go"],
}


def benefits_for(name: str) -> Optional[List[str]]:
    """Return benefit list for a cleaned food name, or None if no match.

    Match strategy:
      1. Exact lowercase match
      2. Whole-word containment (e.g. "Apple, raw" contains "apple")
      3. Multi-token "all tokens present" (e.g. "chicken breast" in "boneless chicken breast")
    """
    if not name:
        return None
    n = name.lower().strip()

    if n in FOOD_BENEFITS:
        return FOOD_BENEFITS[n]

    padded = f" {n} "
    for key, vals in FOOD_BENEFITS.items():
        if f" {key} " in padded:
            return vals

    name_tokens = set(n.replace(",", " ").split())
    best_key: Optional[str] = None
    best_len = 0
    for key in FOOD_BENEFITS:
        toks = key.split()
        if len(toks) < 2:
            continue
        if all(t in name_tokens for t in toks) and len(toks) > best_len:
            best_key = key
            best_len = len(toks)
    if best_key:
        return FOOD_BENEFITS[best_key]
    return None
