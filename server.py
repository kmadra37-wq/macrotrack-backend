import os
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, APIRouter, HTTPException
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import MongoClient
import os
import json
import re
import asyncio
import threading
import logging
import base64
import uuid
import httpx
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Optional, Literal, Any, Dict
from datetime import datetime, timezone

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env", override=True)

mongo_url = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017")
db_name = os.environ.get("DB_NAME", "macrotrack")

LOCAL_DB_FILE = ROOT_DIR / ".local_db.json"
local_db_lock = threading.Lock()

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

mongo_db = None
try:
    client = AsyncIOMotorClient(
        mongo_url,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
    )
    sync_client = MongoClient(
        mongo_url,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
    )
    sync_client.admin.command("ping")
    mongo_db = client[db_name]
    logger.info(f"MongoDB connected at {mongo_url}, using database {db_name}")
except Exception as e:
    logger.info(f"MongoDB unavailable, using local fallback: {e}")

# Optionally force local heuristic fallback for AI (skip remote calls)
FORCE_LOCAL_AI = os.environ.get("FORCE_LOCAL_AI", "").strip().lower() in ("1", "true", "yes")

class LocalCursor:
    def __init__(self, docs: List[Dict[str, Any]]):
        self.docs = docs

    def sort(self, sort_fields, *args):
        if isinstance(sort_fields, list):
            self.docs.sort(key=lambda d: tuple(d.get(k, None) for k, _ in sort_fields))
        elif isinstance(sort_fields, tuple) and len(sort_fields) == 2:
            key, order = sort_fields
            self.docs.sort(key=lambda d: d.get(key, None), reverse=(order < 0))
        return self

    def limit(self, n: int):
        self.docs = self.docs[:n]
        return self

    async def to_list(self, limit: int = 0):
        return self.docs[:limit] if limit else self.docs

    def __aiter__(self):
        self._iter = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._iter)
        except StopIteration:
            raise StopAsyncIteration

class LocalCollection:
    def __init__(self, parent: "SafeDatabase", name: str):
        self.parent = parent
        self.name = name

    def _load(self) -> List[Dict[str, Any]]:
        try:
            if LOCAL_DB_FILE.exists():
                data = json.loads(LOCAL_DB_FILE.read_text())
                return data.get(self.name, []) if isinstance(data, dict) else []
        except Exception:
            return []
        return []

    def _save(self, docs: List[Dict[str, Any]]) -> None:
        with local_db_lock:
            try:
                store = {}
                if LOCAL_DB_FILE.exists():
                    store = json.loads(LOCAL_DB_FILE.read_text())
                store[self.name] = docs
                LOCAL_DB_FILE.write_text(json.dumps(store, indent=2))
            except Exception as e:
                logger.info(f"local db save failed for {self.name}: {e}")

    async def find_one(self, query: dict, projection: Optional[dict] = None):
        docs = self._load()
        for doc in docs:
            if all(doc.get(k) == v for k, v in (query or {}).items()):
                return doc
        return None

    async def insert_one(self, doc: dict):
        docs = self._load()
        docs.append(doc)
        self._save(docs)
        return type("R", (), {"inserted_id": doc.get("id")})

    async def delete_one(self, query: dict):
        docs = self._load()
        deleted_count = 0
        new_docs = []
        for doc in docs:
            if deleted_count == 0 and all(doc.get(k) == v for k, v in (query or {}).items()):
                deleted_count = 1
                continue
            new_docs.append(doc)
        if deleted_count:
            self._save(new_docs)
        return type("R", (), {"deleted_count": deleted_count})

    async def update_one(self, query: dict, update: dict, upsert: bool = False):
        docs = self._load()
        match_index = None
        for i, doc in enumerate(docs):
            if all(doc.get(k) == v for k, v in (query or {}).items()):
                match_index = i
                break
        if match_index is None and upsert:
            new_doc = {**query}
            docs.append(new_doc)
            match_index = len(docs) - 1
        if match_index is not None:
            doc = docs[match_index]
            if "$set" in update:
                doc.update(update["$set"])
            if "$inc" in update:
                for key, amt in update["$inc"].items():
                    doc[key] = float(doc.get(key, 0)) + float(amt)
            docs[match_index] = doc
            self._save(docs)
        return type("R", (), {"matched_count": 1 if match_index is not None else 0, "upserted_id": docs[match_index].get("id") if match_index is not None else None})

    def find(self, query: dict = None, projection: Optional[dict] = None):
        docs = self._load()
        filtered = [doc for doc in docs if all(doc.get(k) == v for k, v in (query or {}).items())]
        return LocalCursor(filtered)

    def aggregate(self, pipeline: list):
        docs = self._load()
        out = docs
        for stage in pipeline:
            if "$match" in stage:
                criteria = stage["$match"]
                out = [doc for doc in out if all(doc.get(k) == v for k, v in criteria.items())]
            elif "$sort" in stage:
                sort_fields = list(stage["$sort"].items())
                out.sort(key=lambda d: tuple(d.get(k) for k, _ in sort_fields), reverse=any(v < 0 for _, v in sort_fields))
            elif "$limit" in stage:
                out = out[: stage["$limit"]]
        return LocalCursor(out)

class SafeCollection:
    def __init__(self, parent: "SafeDatabase", name: str):
        self.parent = parent
        self.name = name

    def _mongo_collection(self):
        return self.parent.mongo_db[self.name] if self.parent.mongo_db is not None else None

    async def find_one(self, query: dict, projection: Optional[dict] = None):
        col = self._mongo_collection()
        if col is not None:
            try:
                return await col.find_one(query, projection)
            except Exception as e:
                logger.info(f"mongo find_one failed for {self.name}: {e}")
        return await self.parent.local_col(self.name).find_one(query, projection)

    async def insert_one(self, doc: dict):
        col = self._mongo_collection()
        if col is not None:
            try:
                return await col.insert_one(doc)
            except Exception as e:
                logger.info(f"mongo insert_one failed for {self.name}: {e}")
        return await self.parent.local_col(self.name).insert_one(doc)

    async def delete_one(self, query: dict):
        col = self._mongo_collection()
        if col is not None:
            try:
                return await col.delete_one(query)
            except Exception as e:
                logger.info(f"mongo delete_one failed for {self.name}: {e}")
        return await self.parent.local_col(self.name).delete_one(query)

    async def update_one(self, query: dict, update: dict, upsert: bool = False):
        col = self._mongo_collection()
        if col is not None:
            try:
                return await col.update_one(query, update, upsert=upsert)
            except Exception as e:
                logger.info(f"mongo update_one failed for {self.name}: {e}")
        return await self.parent.local_col(self.name).update_one(query, update, upsert=upsert)

    def find(self, query: dict = None, projection: Optional[dict] = None):
        col = self._mongo_collection()
        if col is not None:
            try:
                return col.find(query or {}, projection)
            except Exception as e:
                logger.info(f"mongo find failed for {self.name}: {e}")
        return self.parent.local_col(self.name).find(query or {}, projection)

    def aggregate(self, pipeline: list):
        col = self._mongo_collection()
        if col is not None:
            try:
                return col.aggregate(pipeline)
            except Exception as e:
                logger.info(f"mongo aggregate failed for {self.name}: {e}")
        return self.parent.local_col(self.name).aggregate(pipeline)

class SafeDatabase:
    def __init__(self, mongo_db: Any):
        self.mongo_db = mongo_db
        self._cache: Dict[str, LocalCollection] = {}

    def local_col(self, name: str) -> LocalCollection:
        if name not in self._cache:
            self._cache[name] = LocalCollection(self, name)
        return self._cache[name]

    def __getattr__(self, name: str) -> SafeCollection:
        return SafeCollection(self, name)

try:
    db = SafeDatabase(mongo_db)
except Exception as e:
    logger.info(f"mongo db init failed: {e}")
    db = SafeDatabase(None)

EMERGENT_LLM_KEY = os.environ.get("EMERGENT_LLM_KEY", "")

app = FastAPI()
api_router = APIRouter(prefix="/api")


# ----------------------------- MODELS -----------------------------
class AnalyzedIngredient(BaseModel):
    name: str
    weight_grams: float = 0
    calories: float = 0
    protein: float = 0
    carbs: float = 0
    fat: float = 0
    confidence: float = 0.7  # 0..1 — how sure the model is this ingredient is present
    user_edited: bool = False


class FoodProduct(BaseModel):
    name: str
    calories: float
    protein: float
    carbs: float
    fat: float
    serving_size: float = 100
    serving_unit: str = "g"
    benefits: List[str] = []
    alternative_suggestion: Optional[str] = None
    barcode: Optional[str] = None
    ingredients_list: List[AnalyzedIngredient] = []
    brand: Optional[str] = None
    fiber: float = 0
    sugar: float = 0
    sodium_mg: float = 0
    caffeine_mg: float = 0
    vitamins: List[str] = []


class AnalyzeFoodReq(BaseModel):
    image_base64: str
    notes: Optional[str] = ""


class FoodLogEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str = "default"
    date: str
    meal_type: Literal["breakfast", "lunch", "dinner", "snack"] = "snack"
    name: str
    calories: float
    protein: float
    carbs: float
    fat: float
    serving_size: float = 100
    serving_unit: str = "g"
    servings: float = 1
    benefits: List[str] = []
    alternative_suggestion: Optional[str] = None
    ingredients_list: List[AnalyzedIngredient] = []
    health_score: Optional[int] = None
    health_label: Optional[str] = None
    health_color: Optional[str] = None
    health_explanation: Optional[str] = None
    logged_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class FoodLogCreate(BaseModel):
    date: str
    meal_type: Literal["breakfast", "lunch", "dinner", "snack"] = "snack"
    name: str
    calories: float
    protein: float
    carbs: float
    fat: float
    serving_size: float = 100
    serving_unit: str = "g"
    servings: float = 1
    benefits: List[str] = []
    alternative_suggestion: Optional[str] = None
    ingredients_list: List[AnalyzedIngredient] = []
    health_score: Optional[int] = None
    health_label: Optional[str] = None
    health_color: Optional[str] = None
    health_explanation: Optional[str] = None


class WeightLog(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str = "default"
    weight: float
    date: str
    logged_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class WeightLogCreate(BaseModel):
    weight: float
    date: str


class WaterLog(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str = "default"
    date: str
    cups: float
    milliliters: float
    logged_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class WaterLogCreate(BaseModel):
    date: str
    cups: float
    milliliters: float


class ActivityLog(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str = "default"
    date: str
    type: str
    duration_minutes: float
    intensity: Literal["mild", "moderate", "intense", "extreme"] = "moderate"
    calories_burned: float
    notes: Optional[str] = ""
    logged_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ActivityLogCreate(BaseModel):
    date: str
    type: str
    duration_minutes: float
    intensity: Literal["mild", "moderate", "intense", "extreme"] = "moderate"
    calories_burned: float
    notes: Optional[str] = ""


# ----------------------------- GEMINI VISION -----------------------------
NUTRITION_SYSTEM_PROMPT = """You are a precision nutritional analyzer. Given a food image (plus optional user note), identify the food and estimate its macros AND key micronutrients as accurately as possible.

Rules:
- Estimate visible portion size based on typical plate / hand / container references.
- If multiple foods, return aggregate macros + the ingredient breakdown.
- Be honest about uncertainty by picking realistic mid-range estimates from USDA reference data.
- benefits[]: 2-4 SHORT punchy phrases about what this food DOES for you. Examples: "Debloats", "Boosts sleep", "Muscle protein synthesis", "Sustained energy", "Skin health", "Aids recovery". Be specific and useful.
- Output ONLY a JSON object, no markdown, no commentary.

JSON schema:
{
  "name": "string (concise dish name)",
  "calories": number (kcal for the visible portion),
  "protein": number (g),
  "carbs": number (g),
  "fat": number (g),
  "fiber": number (g),
  "sugar": number (g),
  "sodium_mg": number,
  "caffeine_mg": number,
  "vitamins": ["short list like 'Vitamin C', 'B6', 'Potassium'"],
  "serving_size": number (grams of the analyzed portion),
  "serving_unit": "g",
  "benefits": ["Debloats", "Sustained energy"],
  "alternative_suggestion": "one short healthier swap or null",
  "ingredients_list": [
    {"name": "string", "weight_grams": number, "calories": number, "protein": number, "carbs": number, "fat": number}
  ]
}"""


def _extract_json(text: str) -> Optional[dict]:
    if not text:
        return None
    # Strip markdown fences
    text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text.strip())
    try:
        return json.loads(text)
    except Exception:
        # Try to find first { ... } block
        m = re.search(r"\{[\s\S]*\}", text)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None


def _fallback_food_product(reason: str = "AI unavailable. Please retry or log this meal manually.") -> FoodProduct:
    return FoodProduct(
        name="Unrecognized food",
        calories=0,
        protein=0,
        carbs=0,
        fat=0,
        serving_size=100,
        serving_unit="g",
        benefits=[reason],
        alternative_suggestion="Try a clearer photo, or log it manually if the AI can't identify it.",
        ingredients_list=[],
    )


async def analyze_image_with_gemini(image_base64: str, user_note: str = "") -> dict:
    """Vision analysis. Prefers the user's own free Google AI key when configured;
    falls back to the Emergent universal key otherwise."""
    if not image_base64:
        raise HTTPException(400, "No image data received. Please retake the photo.")

    if "," in image_base64 and image_base64.strip().startswith("data:"):
        image_base64 = image_base64.split(",", 1)[1]

    if FORCE_LOCAL_AI:
        logger.info("analyze-food: forcing local AI fallback (FORCE_LOCAL_AI=true)")
        return _fallback_food_product("Forced local AI fallback enabled.")

    note = f"\nUser note: {user_note}" if user_note else ""
    prompt = f"Analyze this food photo and return ONLY the JSON described in the system prompt.{note}"

    direct_available = False
    try:
        from google_ai import has_direct_key, gen_vision, strip_codefence
        direct_available = has_direct_key()
    except Exception as e:
        logger.info(f"google direct vision unavailable: {e}")
        direct_available = False

    if direct_available:
        try:
            raw = await gen_vision(image_base64, prompt, system=NUTRITION_SYSTEM_PROMPT)
            data = _extract_json(strip_codefence(raw if isinstance(raw, str) else str(raw)))
            if data and "name" in data and "calories" in data:
                return data
            logger.info("google direct vision returned invalid nutrition JSON, falling back to Emergent")
        except Exception as e:
            logger.info(f"google direct vision failed, falling back to Emergent: {e}")

    if not EMERGENT_LLM_KEY:
        # Return a gentle, safe fallback analysis so the app can function offline/dev without AI keys.
        logger.warning("physique-analyze: no AI key configured — returning heuristic fallback analysis")
        return (
            "Coach: I couldn't access the AI analysis (development fallback). "
            "From the photo, focus on consistent training and nutrition: aim for a calorie target, progressive strength training 3-4×/week, and adequate protein (about 1.6–2.0 g/kg). "
            "Track progress weekly and take photos under consistent lighting."
        )

    try:
        from emergentintegrations.llm.chat import LlmChat, UserMessage, ImageContent
    except Exception as e:
        logger.info(f"emergent integrations not available: {e}")
        raise HTTPException(503, "AI integration package not installed. Install emergentintegrations or provide GOOGLE_AI_API_KEY.")

    chat = LlmChat(
        api_key=EMERGENT_LLM_KEY,
        session_id=f"food-analyze-{uuid.uuid4()}",
        system_message=NUTRITION_SYSTEM_PROMPT,
    ).with_model("gemini", "gemini-3.1-pro-preview")
    user_msg = UserMessage(
        text=prompt,
        file_contents=[ImageContent(image_base64=image_base64)],
    )

    try:
        reply = await chat.send_message(user_msg)
    except Exception as e:
        raise HTTPException(502, f"AI analysis failed: {e}")

    data = _extract_json(reply if isinstance(reply, str) else str(reply))
    if not data or "name" not in data or "calories" not in data:
        raise HTTPException(502, f"Could not parse nutrition JSON: {reply[:300] if reply else 'empty'}")
    return data


# ---------------------------------------------------------------------------
# AI result cache — keyed on a deterministic hash of the input.
# Massively reduces ongoing AI cost: re-scanning the same photo or analyzing
# the same text meal description twice returns the cached result for $0.
# ---------------------------------------------------------------------------
import hashlib

CACHE_DAYS = 90  # how long to keep a cached AI result usable

def _cache_key(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update((p or "").encode("utf-8", errors="ignore"))
        h.update(b"|")
    return h.hexdigest()


async def ai_cache_get(kind: str, key: str) -> Optional[dict]:
    try:
        doc = await db.ai_cache.find_one({"kind": kind, "key": key}, {"_id": 0, "result": 1, "created_at": 1})
        if not doc:
            return None
        return doc.get("result")
    except Exception as e:
        logger.info(f"ai_cache_get failed: {e}")
        return None


async def ai_cache_set(kind: str, key: str, result: dict) -> None:
    try:
        await db.ai_cache.update_one(
            {"kind": kind, "key": key},
            {"$set": {"result": result, "created_at": datetime.now(timezone.utc).isoformat()}},
            upsert=True,
        )
    except Exception as e:
        logger.info(f"ai_cache_set failed: {e}")


# ----------------------------- ROUTES -----------------------------
@api_router.get("/")
async def root():
    return {"message": "MacroTrack AI backend live"}


@api_router.post("/analyze-food", response_model=FoodProduct)
async def analyze_food(req: AnalyzeFoodReq):
    # ---- 1. Validate inputs ----
    has_google = False
    try:
        from google_ai import has_direct_key
        has_google = has_direct_key()
    except Exception:
        has_google = False

    if not EMERGENT_LLM_KEY and not has_google:
        logger.error("analyze-food: no AI key configured — returning safe fallback")
        return _fallback_food_product("AI service not configured. Please log this meal manually or configure GOOGLE_AI_API_KEY/EMERGENT_LLM_KEY.")

    img = (req.image_base64 or "").strip()
    if not img:
        raise HTTPException(400, "No image data received. Please retake the photo.")

    # Strip data-URL prefix if the client sent one (e.g. "data:image/jpeg;base64,...")
    if img.startswith("data:"):
        try:
            img = img.split(",", 1)[1]
        except Exception:
            raise HTTPException(400, "Image upload was malformed. Please retake the photo.")

    # Sanity check the base64 (also guards against truncated uploads)
    # Expect ≥ 1 KB of raw bytes, < 12 MB after decode (gemini image limit).
    try:
        import base64 as _b64
        decoded = _b64.b64decode(img + "==", validate=False)
        size_kb = len(decoded) / 1024.0
        if size_kb < 1:
            raise HTTPException(400, "Image is too small or corrupted. Try a clearer photo.")
        if size_kb > 12 * 1024:
            raise HTTPException(413, "Image is too large. Please use a smaller photo (under 12 MB).")
        logger.info(f"analyze-food: image received ({size_kb:.0f} KB, note={'yes' if req.notes else 'no'})")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"analyze-food: base64 decode failed: {e}")
        raise HTTPException(400, "Image format not recognised. Please retake the photo.")

    # ---- 2. Cache check — repeat scans of the same photo cost $0 ----
    cache_key = _cache_key("analyze-food-v2", img[:4096], (req.notes or "").strip().lower())
    cached = await ai_cache_get("analyze-food", cache_key)
    if cached:
        logger.info(f"analyze-food: cache HIT (saved one AI call)")
        try:
            return FoodProduct(**cached)
        except Exception:
            pass  # cached payload incompatible — fall through and recompute

    # ---- 3. Call Gemini vision (wrapped) ----
    try:
        data = await analyze_image_with_gemini(img, req.notes or "")
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        logger.warning("analyze-food: gemini call timed out")
        return _fallback_food_product("AI timeout. Please review manually.")
    except Exception as e:
        logger.exception("analyze-food: gemini call failed")
        msg = str(e).lower()
        if "budget" in msg or "balance" in msg:
            return _fallback_food_product("AI credits exhausted. Please top up your account.")
        if "quota" in msg or "rate" in msg or "429" in msg:
            return _fallback_food_product("AI is busy right now. Please wait and try again.")
        if "no ai key configured" in msg or "no ai key" in msg or "google ai key" in msg or "emergent" in msg:
            raise HTTPException(503, "AI service not configured. Please set GOOGLE_AI_API_KEY or EMERGENT_LLM_KEY in backend/.env.")
        if "key" in msg or "auth" in msg or "401" in msg or "403" in msg:
            return _fallback_food_product("AI authentication failed. Please try again later.")
        return _fallback_food_product("AI analysis failed. Please retry or log this meal manually.")

    if not isinstance(data, dict):
        logger.warning(f"analyze-food: gemini returned non-dict: {type(data).__name__}")
        return _fallback_food_product("AI returned an unreadable response.")

    # ---- 3. Build the response (resilient against partial Gemini output) ----
    ingredients = []
    for ing in data.get("ingredients_list", []) or []:
        try:
            ingredients.append(
                AnalyzedIngredient(
                    name=str(ing.get("name", "item")),
                    weight_grams=float(ing.get("weight_grams", 0) or 0),
                    calories=float(ing.get("calories", 0) or 0),
                    protein=float(ing.get("protein", 0) or 0),
                    carbs=float(ing.get("carbs", 0) or 0),
                    fat=float(ing.get("fat", 0) or 0),
                    confidence=float(ing.get("confidence", 0.75) or 0.75),
                    user_edited=False,
                )
            )
        except Exception:
            continue

    try:
        result = FoodProduct(
            name=str(data.get("name", "Unknown food")),
            calories=float(data.get("calories", 0) or 0),
            protein=float(data.get("protein", 0) or 0),
            carbs=float(data.get("carbs", 0) or 0),
            fat=float(data.get("fat", 0) or 0),
            serving_size=float(data.get("serving_size", 100) or 100),
            serving_unit=str(data.get("serving_unit", "g")),
            benefits=[str(b) for b in (data.get("benefits") or [])][:4],
            alternative_suggestion=data.get("alternative_suggestion"),
            ingredients_list=ingredients,
            fiber=float(data.get("fiber", 0) or 0),
            sugar=float(data.get("sugar", 0) or 0),
            sodium_mg=float(data.get("sodium_mg", 0) or 0),
            caffeine_mg=float(data.get("caffeine_mg", 0) or 0),
            vitamins=[str(v) for v in (data.get("vitamins") or [])][:6],
        )
    except Exception as e:
        logger.exception(f"analyze-food: failed to assemble FoodProduct: {e}")
        return _fallback_food_product("AI returned an unreadable response. Please try again with a clearer photo.")

    if result.calories <= 0 and not ingredients:
        # Gemini produced no usable nutrition data. Return a safe fallback so the frontend
        # always receives valid JSON and can let users log manually.
        return _fallback_food_product("We couldn't identify food in that photo. Try a clearer shot or log it manually.")

    logger.info(f"analyze-food: success — {result.name} ({round(result.calories)} kcal, {len(ingredients)} ingredients)")
    # Cache the result so re-scanning the same photo is free next time
    try:
        await ai_cache_set("analyze-food", cache_key, result.model_dump())
    except Exception:
        pass
    return result


# ----- AI Meal Analysis (text-based, returns editable ingredient breakdown) -----
class AnalyzeMealTextReq(BaseModel):
    description: str
    notes: Optional[str] = ""


@api_router.post("/analyze-meal-text", response_model=FoodProduct)
async def analyze_meal_text(req: AnalyzeMealTextReq):
    """Same shape as /analyze-food but takes a text description instead of an image.
    Used by the editable meal-breakdown UI when there's no photo (e.g. "chicken rice bowl").
    """
    # Allow either a direct Google AI key or the Emergent universal key.
    try:
        from google_ai import has_direct_key
        google_available = has_direct_key()
    except Exception:
        google_available = False
    if not EMERGENT_LLM_KEY and not google_available:
        logger.error("analyze-meal-text: no AI key configured — returning safe fallback")
        return _fallback_food_product("AI service not configured. Please log this meal manually or provide an AI key.")
    desc = (req.description or "").strip()
    if not desc:
        raise HTTPException(400, "description required")

    # Cache: same meal description twice → free
    mt_key = _cache_key("meal-text-v1", desc.lower(), (req.notes or "").strip().lower())
    cached = await ai_cache_get("meal-text", mt_key)
    if cached:
        logger.info(f"analyze-meal-text: cache HIT — {desc[:40]}")
        try:
            return FoodProduct(**cached)
        except Exception:
            pass

    MEAL_SYS = (
        "You are a nutrition AI. Break the user's meal description into individual "
        "ingredients with realistic gram weights and macros. Return STRICT JSON with "
        "this exact schema (no markdown):\n"
        "{\n"
        "  \"name\": str,            // catchy meal name\n"
        "  \"calories\": float,      // total kcal\n"
        "  \"protein\": float,       // g\n"
        "  \"carbs\": float,         // g\n"
        "  \"fat\": float,           // g\n"
        "  \"serving_size\": 1,\n"
        "  \"serving_unit\": \"meal\",\n"
        "  \"benefits\": [str],     // 2-3 short benefit phrases\n"
        "  \"ingredients_list\": [\n"
        "    { \"name\": str, \"weight_grams\": float, \"calories\": float, \"protein\": float, \"carbs\": float, \"fat\": float, \"confidence\": 0..1 }\n"
        "  ]\n"
        "}\n"
        "Be realistic about portions. Confidence reflects how sure you are this "
        "ingredient is in the meal."
    )

    # Try Google first, then Emergent fallback
    reply: Optional[str] = None
    try:
        from google_ai import has_direct_key, gen_text, strip_codefence
        if has_direct_key():
            reply = await gen_text(user_msg, system=MEAL_SYS)
            reply = strip_codefence(reply or "")
    except Exception as e:
        logger.info(f"google direct meal-text failed, falling back: {e}")
        reply = None

    # Path B — Emergent fallback
    if not reply:
        if not EMERGENT_LLM_KEY:
            raise HTTPException(503, "AI service not configured. Set GOOGLE_AI_API_KEY or EMERGENT_LLM_KEY in backend/.env.")
        try:
            from emergentintegrations.llm.chat import LlmChat, UserMessage  # local import
        except Exception as e:
            logger.info(f"meal-text: emergent integration unavailable: {e}")
            raise HTTPException(503, "AI integration package not installed. Install emergentintegrations or provide GOOGLE_AI_API_KEY.")
    
    user_msg = desc + (f"\n\nUser notes: {req.notes}" if req.notes else "")

    # Path A — direct Google AI Studio key (FREE)
    reply: Optional[str] = None
    try:
        from google_ai import has_direct_key, gen_text, strip_codefence
        if has_direct_key():
            reply = await gen_text(user_msg, system=MEAL_SYS)
            reply = strip_codefence(reply or "")
    except Exception as e:
        logger.info(f"google direct meal-text failed, falling back: {e}")
        reply = None

    # Path B — Emergent fallback
    if not reply:
        if not EMERGENT_LLM_KEY:
            raise HTTPException(503, "AI service not configured. Set GOOGLE_AI_API_KEY or EMERGENT_LLM_KEY in backend/.env.")
        try:
            from emergentintegrations.llm.chat import LlmChat, UserMessage
        except Exception as e:
            logger.info(f"meal-text: emergent integration unavailable: {e}")
            raise HTTPException(503, "AI integration package not installed. Install emergentintegrations or provide GOOGLE_AI_API_KEY.")
        chat = LlmChat(
            api_key=EMERGENT_LLM_KEY,
            session_id=f"meal-text-{uuid.uuid4()}",
            system_message=MEAL_SYS,
        ).with_model("gemini", "gemini-3.1-pro-preview")
        try:
            reply = await chat.send_message(UserMessage(text=user_msg))
        except Exception as e:
            raise HTTPException(502, f"Meal analysis failed: {e}")

    text = reply if isinstance(reply, str) else str(reply)
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
    except Exception as e:
        raise HTTPException(502, f"Could not parse meal JSON: {e}")

    ingredients = []
    for ing in data.get("ingredients_list", []) or []:
        try:
            ingredients.append(AnalyzedIngredient(
                name=str(ing.get("name", "item")),
                weight_grams=float(ing.get("weight_grams", 0) or 0),
                calories=float(ing.get("calories", 0) or 0),
                protein=float(ing.get("protein", 0) or 0),
                carbs=float(ing.get("carbs", 0) or 0),
                fat=float(ing.get("fat", 0) or 0),
                confidence=float(ing.get("confidence", 0.75) or 0.75),
                user_edited=False,
            ))
        except Exception:
            continue

    result = FoodProduct(
        name=str(data.get("name", desc[:60])),
        calories=float(data.get("calories", 0) or 0),
        protein=float(data.get("protein", 0) or 0),
        carbs=float(data.get("carbs", 0) or 0),
        fat=float(data.get("fat", 0) or 0),
        serving_size=1,
        serving_unit=str(data.get("serving_unit", "meal")),
        benefits=[str(b) for b in (data.get("benefits") or [])][:4],
        ingredients_list=ingredients,
    )
    # Cache for free repeat lookups
    try:
        await ai_cache_set("meal-text", mt_key, result.model_dump())
    except Exception:
        pass
    return result


@api_router.get("/barcode-lookup/{barcode}", response_model=FoodProduct)
async def barcode_lookup(barcode: str):
    barcode = barcode.strip()
    if not barcode.isdigit() or len(barcode) < 6:
        raise HTTPException(400, "Invalid barcode")

    url = f"https://world.openfoodfacts.org/api/v2/product/{barcode}.json"
    try:
        async with httpx.AsyncClient(timeout=10.0) as hc:
            r = await hc.get(url, headers={"User-Agent": "MacroTrackAI/1.0"})
        if r.status_code != 200:
            raise HTTPException(404, "Product not found")
        try:
            payload = r.json()
        except Exception:
            raise HTTPException(502, "OpenFoodFacts returned non-JSON")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"OpenFoodFacts unreachable: {e}")

    if payload.get("status") != 1 or "product" not in payload:
        raise HTTPException(404, "Barcode not in database")

    p = payload["product"]
    n = p.get("nutriments", {}) or {}

    # Per-100g values
    cal = n.get("energy-kcal_100g") or n.get("energy-kcal") or 0
    protein = n.get("proteins_100g") or n.get("proteins") or 0
    carbs = n.get("carbohydrates_100g") or n.get("carbohydrates") or 0
    fat = n.get("fat_100g") or n.get("fat") or 0

    name = p.get("product_name") or p.get("generic_name") or "Unknown product"
    brand = p.get("brands") or None

    benefits = []
    if p.get("nutrition_grade_fr"):
        benefits.append(f"Nutri-Score {str(p['nutrition_grade_fr']).upper()}")
    if p.get("nova_group"):
        benefits.append(f"NOVA group {p['nova_group']}")
    if n.get("fiber_100g"):
        benefits.append(f"{round(float(n['fiber_100g']),1)}g fiber / 100g")

    return FoodProduct(
        name=name,
        calories=float(cal or 0),
        protein=float(protein or 0),
        carbs=float(carbs or 0),
        fat=float(fat or 0),
        serving_size=100,
        serving_unit="g",
        benefits=benefits,
        barcode=barcode,
        brand=brand,
    )


# ---- Food log ----
@api_router.post("/food-log", response_model=FoodLogEntry)
async def create_food_log(item: FoodLogCreate):
    payload = item.model_dump()
    # Auto-attach benefits
    if not payload.get("benefits"):
        try:
            from food_benefits import benefits_for
            b = benefits_for(payload.get("name", ""))
            if b:
                payload["benefits"] = b
        except Exception:
            pass
    # Auto-compute health score if not provided
    if payload.get("health_score") is None:
        try:
            from food_quality import score_food
            sc = score_food(payload)
            payload["health_score"] = sc["score"]
            payload["health_label"] = sc["label"]
            payload["health_color"] = sc["color"]
            payload["health_explanation"] = sc["explanation"]
        except Exception as e:
            logger.info(f"health score compute failed: {e}")
    entry = FoodLogEntry(**payload)
    await db.food_logs.insert_one(entry.model_dump())
    try:
        await _bump_popularity(entry.name)
    except Exception:
        pass
    return entry


@api_router.get("/food-log", response_model=List[FoodLogEntry])
async def list_food_log(date: Optional[str] = None):
    q = {"user_id": "default"}
    if date:
        q["date"] = date
    docs = await db.food_logs.find(q, {"_id": 0}).sort("logged_at", -1).to_list(500)
    return [FoodLogEntry(**d) for d in docs]


@api_router.delete("/food-log/{entry_id}")
async def delete_food_log(entry_id: str):
    res = await db.food_logs.delete_one({"id": entry_id})
    return {"deleted": res.deleted_count}


# ---- Weight log ----
@api_router.post("/weight-log", response_model=WeightLog)
async def create_weight_log(item: WeightLogCreate):
    entry = WeightLog(**item.model_dump())
    await db.weight_logs.insert_one(entry.model_dump())
    return entry


@api_router.get("/weight-log", response_model=List[WeightLog])
async def list_weight_log():
    docs = await db.weight_logs.find({"user_id": "default"}, {"_id": 0}).sort("date", 1).to_list(500)
    return [WeightLog(**d) for d in docs]


# ---- Water log ----
@api_router.post("/water-log", response_model=WaterLog)
async def create_water_log(item: WaterLogCreate):
    entry = WaterLog(**item.model_dump())
    await db.water_logs.insert_one(entry.model_dump())
    return entry


@api_router.get("/water-log", response_model=List[WaterLog])
async def list_water_log(date: Optional[str] = None):
    q = {"user_id": "default"}
    if date:
        q["date"] = date
    docs = await db.water_logs.find(q, {"_id": 0}).sort("logged_at", -1).to_list(500)
    return [WaterLog(**d) for d in docs]


@api_router.delete("/water-log/{wid}")
async def delete_water_log(wid: str):
    res = await db.water_logs.delete_one({"id": wid})
    return {"deleted": res.deleted_count}


# ---- Activity log ----
@api_router.post("/activity-log", response_model=ActivityLog)
async def create_activity_log(item: ActivityLogCreate):
    entry = ActivityLog(**item.model_dump())
    await db.activity_logs.insert_one(entry.model_dump())
    return entry


@api_router.get("/activity-log", response_model=List[ActivityLog])
async def list_activity_log(date: Optional[str] = None):
    q = {"user_id": "default"}
    if date:
        q["date"] = date
    docs = await db.activity_logs.find(q, {"_id": 0}).sort("logged_at", -1).to_list(500)
    return [ActivityLog(**d) for d in docs]


@api_router.delete("/activity-log/{aid}")
async def delete_activity_log(aid: str):
    res = await db.activity_logs.delete_one({"id": aid})
    return {"deleted": res.deleted_count}


# ----------------------------- PHYSIQUE PHOTO COACH -----------------------------
class PhysiqueReq(BaseModel):
    image_base64: str
    goal_mode: str = "maintain"
    user_note: str = ""

PHYSIQUE_PROMPT = """You are a supportive physique analysis coach. You see a single photo a person took of themselves.

Style:
- Be encouraging, non-clinical, never weigh-shame.
- 3 short sections separated by blank lines:
  1. **What I see** — visible muscle development, body composition cues (2 sentences).
  2. **To reach your goal** — 2-3 concrete tips matching their goal_mode (cut / athletic / lean_gain / maintain).
  3. **Quick wins this week** — 2-3 specific actions (training focus, food focus, recovery).
- Use bullet points or short paragraphs — easy to scan.
- Never estimate body fat percentage with a number — describe relatively (e.g. "lean", "moderate", "athletic build").
- Never make medical claims.
- If the image isn't a person/physique photo, reply with just: "Couldn't see a clear physique photo — try a well-lit mirror selfie."
"""


async def _strip_data_prefix(image_base64: str) -> str:
    if "," in image_base64 and image_base64.strip().startswith("data:"):
        return image_base64.split(",", 1)[1]
    return image_base64


async def _analyze_physique_image(image_base64: str, goal_mode: str, user_note: str = "") -> str:
    image_base64 = await _strip_data_prefix(image_base64)
    if not image_base64:
        raise HTTPException(400, "image_base64 required")

    prompt = PHYSIQUE_PROMPT + f"\n\nUser goal_mode: {goal_mode}"
    if user_note:
        prompt += f"\nUser note: {user_note}"

    # Path A — direct Google AI key
    try:
        from google_ai import has_direct_key, gen_vision, strip_codefence
        if has_direct_key():
            logger.info("physique-analyze: using direct Google AI key")
            raw = await gen_vision(image_base64, "Analyze this physique photo with a supportive, coach-style response.", system=prompt)
            return strip_codefence(raw if isinstance(raw, str) else str(raw))
    except Exception as e:
        logger.info(f"physique-analyze: direct Google AI failed, falling back: {e}")

    if not EMERGENT_LLM_KEY:
        raise HTTPException(503, "AI service not configured. Set GOOGLE_AI_API_KEY or EMERGENT_LLM_KEY in backend/.env.")

    try:
        from emergentintegrations.llm.chat import LlmChat, UserMessage, ImageContent
    except Exception as e:
        logger.info(f"physique-analyze: emergent integration unavailable: {e}")
        raise HTTPException(503, "AI integration package not installed. Install emergentintegrations or provide GOOGLE_AI_API_KEY.")

    chat = LlmChat(
        api_key=EMERGENT_LLM_KEY,
        session_id=f"physique-{uuid.uuid4()}",
        system_message=prompt,
    ).with_model("gemini", "gemini-3.1-pro-preview")

    msg = UserMessage(
        text="Analyze this physique photo.",
        file_contents=[ImageContent(image_base64=image_base64)],
    )

    reply = await chat.send_message(msg)
    return reply if isinstance(reply, str) else str(reply)


@api_router.post("/physique-analyze")
async def physique_analyze(req: PhysiqueReq):
    try:
        analysis_text = await _analyze_physique_image(req.image_base64, req.goal_mode, req.user_note)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Physique analysis failed: {e}")

    entry = {
        "id": str(uuid.uuid4()),
        "user_id": "default",
        "image_base64": await _strip_data_prefix(req.image_base64),
        "analysis": analysis_text,
        "goal_mode": req.goal_mode,
        "user_note": req.user_note or "",
        "logged_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        await db.physique_logs.insert_one(entry)
    except Exception as e:
        logger.warning(f"physique log save failed: {e}")
    return {"analysis": analysis_text, "log_id": entry["id"]}


@api_router.get("/physique-log")
async def list_physique_log(limit: int = 30):
    docs = await db.physique_logs.find(
        {"user_id": "default"}, {"_id": 0}
    ).sort("logged_at", -1).limit(max(1, min(60, limit))).to_list(limit)
    return {"results": docs}


@api_router.delete("/physique-log/{lid}")
async def delete_physique_log(lid: str):
    res = await db.physique_logs.delete_one({"id": lid})
    return {"deleted": res.deleted_count}


# ----------------------------- SOCIAL RECIPE IMPORT -----------------------------
class ImportRecipeReq(BaseModel):
    url: str
    force_refresh: bool = False


# User-curated "popular picks" (most-loved shorts across multiple creators)
POPULAR_PICKS: List[str] = [
    "X_km9cjIITE", "nDA-ldWhK6M", "GizwkRG_QOY", "J_LoaHeUCBc",
    "Jn6ynlY3qEE", "SQzYxBZm49k", "Tu_PMFW5Vvg", "K3Pr2kS3TiI",
    "_6bRfNW9SfY", "IGXBR_vrjug", "iZYz2qtGYDs",
]

# Curated fitness/food creators (more can be added)
CREATORS_CATALOG: List[dict] = [
    {"handle": "panaceapalm", "label": "Panacea Palm", "note": "Simple ingredients"},
    {"handle": "FlexibleDietingLifestyle", "label": "Flexible Dieting", "note": "Macro-friendly"},
    {"handle": "joeysweenz", "label": "Joey Sweenz", "note": "Viral high-protein"},
    {"handle": "maxweberfitness", "label": "Max Weber", "note": "Protein recipes"},
    {"handle": "anabolickitchen", "label": "Anabolic Kitchen", "note": "Low-cal volume"},
    {"handle": "mealsbymeix", "label": "Meals by Meix", "note": "Healthy & quick"},
]


def _yt_video_id(url: str) -> Optional[str]:
    m = re.search(r"(?:youtube\.com/(?:shorts/|watch\?v=|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else None


async def _parse_recipe_with_gemini(title: str, body_blob: str, source: str) -> dict:
    parse_prompt = f"""You convert a social-media food video into a structured recipe.

Source: {source}
Title: {title or "(unknown)"}
Transcript/Description: {body_blob or "(none — infer from title)"}

Rules:
- Output ONLY JSON, no markdown, no commentary.
- For each ingredient include `amount` (verbatim from creator if mentioned, otherwise estimated), `grams` approximation, and `alt` field with one alternative unit (e.g. "2 tbsp" or "1 cup").
- Estimate per-serving macros conservatively if numbers missing (use USDA averages).
- 3-8 numbered instructions in your own words.
- Pick meal_type from breakfast / lunch / dinner / snack (use snack for sweet treats).
- Tags should be short, lowercase descriptors (e.g. "high-protein", "sweet-treat", "savoury", "fast", "viral").
- If clearly NOT food/recipe content, return {{"error":"not_a_recipe"}}.

JSON schema:
{{
  "name": "string",
  "summary": "string (1 sentence)",
  "meal_type": "breakfast"|"lunch"|"dinner"|"snack",
  "servings": number,
  "tags": ["string"],
  "ingredients": [
    {{"name":"string","amount":"string","grams":number,"alt":"string"}}
  ],
  "instructions": ["string"],
  "per_serving": {{"calories":number,"protein":number,"carbs":number,"fat":number}}
}}"""

    from emergentintegrations.llm.chat import LlmChat, UserMessage
    chat = LlmChat(
        api_key=EMERGENT_LLM_KEY,
        session_id=f"recipe-import-{uuid.uuid4()}",
        system_message="You are a precise recipe-extraction assistant. JSON only.",
    ).with_model("gemini", "gemini-3.1-pro-preview")
    reply = await chat.send_message(UserMessage(text=parse_prompt))
    data = _extract_json(reply if isinstance(reply, str) else str(reply))
    if not data:
        raise HTTPException(502, "Could not parse recipe from this URL")
    if data.get("error") == "not_a_recipe":
        raise HTTPException(400, "This video doesn't look like a recipe")
    return data


async def _fetch_youtube_meta(video_id: str) -> tuple[str, str, str]:
    """Returns (title, transcript_text, thumbnail)."""
    thumbnail = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    transcript_text = ""
    title = ""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        api_inst = YouTubeTranscriptApi()
        fetched = api_inst.fetch(video_id, languages=["en", "en-US", "en-GB"])
        transcript_text = " ".join(seg.text for seg in fetched.snippets)[:6000]
    except Exception as e:
        logger.info(f"transcript unavailable for {video_id}: {e}")
    try:
        async with httpx.AsyncClient(timeout=8.0) as hc:
            r = await hc.get(
                f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
            )
        if r.status_code == 200:
            try:
                title = r.json().get("title", "")
            except Exception:
                title = ""
    except Exception:
        pass
    return title, transcript_text, thumbnail


@api_router.post("/import-recipe-url")
async def import_recipe_url(req: ImportRecipeReq):
    url = (req.url or "").strip()
    if not url or not url.startswith(("http://", "https://")):
        raise HTTPException(400, "Valid http/https url required")

    video_id = _yt_video_id(url)
    source = "youtube" if video_id else ("tiktok" if "tiktok.com" in url else ("instagram" if "instagram.com" in url else "web"))
    cache_key = video_id or url

    # Cache hit
    if not req.force_refresh:
        cached = await db.recipe_cache.find_one({"cache_key": cache_key}, {"_id": 0})
        if cached:
            cached["cached"] = True
            return cached

    title = ""
    transcript_text = ""
    description = ""
    thumbnail = ""

    if video_id:
        title, transcript_text, thumbnail = await _fetch_youtube_meta(video_id)
    else:
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as hc:
                r = await hc.get(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"})
            html = r.text
            for prop, target in (("og:title", "title"), ("og:description", "description"), ("og:image", "thumbnail")):
                m = re.search(rf'<meta[^>]+property=["\']{prop}["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
                if not m:
                    m = re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']{prop}["\']', html, re.I)
                if m:
                    val = m.group(1)
                    if target == "title": title = val
                    elif target == "description": description = val
                    else: thumbnail = val
        except Exception as e:
            logger.info(f"web meta fetch failed: {e}")

    body_blob = (transcript_text or description or "")[:6000]
    if not (title or body_blob):
        raise HTTPException(400, "Could not extract recipe data from URL. Make sure the video is public.")

    # Try Google AI first if a direct key is configured, else fall back to Emergent LLM.
    data = None
    try:
        from google_ai import has_direct_key
        direct = has_direct_key()
    except Exception:
        direct = False

    if direct:
        try:
            async def _parse_with_google():
                from google_ai import gen_text, strip_codefence, FALLBACK_MODEL
                parse_prompt = f"""You convert a social-media food video into a structured recipe.

Source: {source}
Title: {title or "(unknown)"}
Transcript/Description: {body_blob or "(none — infer from title)"}

Rules:
- Output ONLY JSON, no markdown, no commentary.
- For each ingredient include `amount` (verbatim from creator if mentioned, otherwise estimated), `grams` approximation, and `alt` field with one alternative unit (e.g. "2 tbsp" or "1 cup").
- Estimate per-serving macros conservatively if numbers missing (use USDA averages).
- 3-8 numbered instructions in your own words.
- Pick meal_type from breakfast / lunch / dinner / snack (use snack for sweet treats).
- Tags should be short, lowercase descriptors (e.g. "high-protein", "sweet-treat", "savoury", "fast", "viral").
- If clearly NOT food/recipe content, return {{"error":"not_a_recipe"}}.

JSON schema:
{{
  "name": "string",
  "summary": "string (1 sentence)",
  "meal_type": "breakfast"|"lunch"|"dinner"|"snack",
  "servings": number,
  "tags": ["string"],
  "ingredients": [
    {{"name":"string","amount":"string","grams":number,"alt":"string"}}
  ],
  "instructions": ["string"],
  "per_serving": {{"calories":number,"protein":number,"carbs":number,"fat":number}}
}}"""
                try:
                    raw = await gen_text(parse_prompt, system="You are a precise recipe-extraction assistant. JSON only.")
                except Exception:
                    # Try a slightly more capable fallback model if available
                    raw = await gen_text(parse_prompt, system="You are a precise recipe-extraction assistant. JSON only.", model=(FALLBACK_MODEL if FALLBACK_MODEL else None))
                return _extract_json(strip_codefence(raw if isinstance(raw, str) else str(raw)))

            data = await _parse_with_google()
        except Exception as e:
            logger.info(f"import-recipe-url: Google AI parsing failed: {e}")

    if data is None:
        if EMERGENT_LLM_KEY:
            try:
                data = await _parse_recipe_with_gemini(title, body_blob, source)
            except ModuleNotFoundError as e:
                logger.info(f"import-recipe-url: LLM integration missing: {e}")
                data = None
            except HTTPException as e:
                # propagate HTTPExceptions from the parser
                raise
            except Exception as e:
                logger.info(f"import-recipe-url: Emergent parsing failed: {e}")

    if data is None:
        logger.info("import-recipe-url: AI parsing unavailable — returning partial metadata only")
        data = {
            "name": title or (url.split('/')[-1] or "Imported link"),
            "summary": description or "",
            "meal_type": "snack",
            "servings": 1,
            "tags": [],
            "ingredients": [],
            "instructions": [],
            "per_serving": {"calories": 0, "protein": 0, "carbs": 0, "fat": 0},
            "ai_unavailable": True,
            "message": "AI parsing unavailable (no LLM key or integration worked).",
        }
    data["source_url"] = url
    data["source"] = source
    data["thumbnail"] = thumbnail
    data["video_id"] = video_id
    data["title_from_source"] = title
    data["cache_key"] = cache_key
    data["cached_at"] = datetime.now(timezone.utc).isoformat()
    data["cached"] = False

    try:
        await db.recipe_cache.update_one(
            {"cache_key": cache_key},
            {"$set": data},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"cache write failed: {e}")

    return data


@api_router.get("/recipe-cache")
async def list_recipe_cache(category: Optional[str] = None, limit: int = 50):
    """List previously-parsed recipes from cache. category filters by meal_type or tag."""
    q: dict = {}
    if category and category != "all":
        cat = category.lower()
        # meal_type direct OR tag substring
        q["$or"] = [
            {"meal_type": cat},
            {"tags": {"$elemMatch": {"$regex": cat, "$options": "i"}}},
        ]
        # tag-based aliases
        if cat in ("sweet", "treat", "treats", "snack"):
            q["$or"].append({"tags": {"$elemMatch": {"$regex": "sweet|treat|dessert", "$options": "i"}}})
            q["$or"].append({"meal_type": "snack"})
        if cat in ("savory", "savoury"):
            q["$or"].append({"tags": {"$elemMatch": {"$regex": "savou?ry|savory", "$options": "i"}}})
        if cat in ("fast", "quick"):
            q["$or"].append({"tags": {"$elemMatch": {"$regex": "fast|quick|easy|simple|5-min|10-min|15-min", "$options": "i"}}})
    cur = db.recipe_cache.find(q, {"_id": 0}).sort("cached_at", -1).limit(max(1, min(200, limit)))
    docs = await cur.to_list(limit)
    return {"category": category or "all", "results": docs}


@api_router.get("/popular-picks")
async def popular_picks():
    """Returns the user's most-recently imported (cached) recipes — fully dynamic."""
    docs = await db.recipe_cache.find({}, {"_id": 0}).sort("cached_at", -1).limit(20).to_list(20)
    items = []
    for c in docs:
        items.append({
            "video_id": c.get("video_id"),
            "url": c.get("source_url"),
            "thumbnail": c.get("thumbnail"),
            "name": c.get("name"),
            "meal_type": c.get("meal_type"),
            "tags": c.get("tags", []),
            "per_serving": c.get("per_serving"),
            "cached": True,
        })
    return {"results": items}


@api_router.get("/creators")
async def creators_list():
    """Returns creators the user has actually imported from (dynamic)."""
    pipeline = [
        {"$match": {"source": "youtube", "source_url": {"$ne": None}}},
        {"$project": {"_id": 0, "source_url": 1, "name": 1}},
    ]
    docs = await db.recipe_cache.aggregate(pipeline).to_list(500)
    # Derive @handle from cached urls — we don't store handle directly, so this is best-effort.
    # Use a small in-memory dedupe on parsed channel domains.
    seen: dict = {}
    for d in docs:
        # We can't reliably parse channel handle from a /shorts/<id> URL without scraping.
        # Group by the first 6 chars of video_id as a stable bucket label.
        url = d.get("source_url") or ""
        if not url:
            continue
        seen.setdefault("imported", {"handle": "imported", "label": "Your imports", "note": f"{len(docs)} recipes"})
    return {"results": list(seen.values())}


class RecipeHelpReq(BaseModel):
    recipe: dict
    question: str
    history: List[dict] = []


@api_router.post("/recipe-help")
async def recipe_help(req: RecipeHelpReq):
    q = (req.question or "").strip()
    if not q:
        raise HTTPException(400, "question required")
    if not req.recipe:
        raise HTTPException(400, "recipe required")

    # Cache: same recipe+question combo → free
    rh_key = _cache_key(
        "recipe-help-v1",
        str(req.recipe.get("name", ""))[:80].lower(),
        q.lower(),
        # include last user history turn so context-dependent answers don't collide
        (req.history[-1].get("content", "")[:120].lower() if req.history else ""),
    )
    cached = await ai_cache_get("recipe-help", rh_key)
    if cached and isinstance(cached.get("reply"), str):
        logger.info(f"recipe-help: cache HIT — {q[:40]}")
        return cached

    from emergentintegrations.llm.chat import LlmChat, UserMessage

    sys_msg = """You are MacroCoach helping the user cook & adapt a specific recipe.
You see the FULL recipe JSON. Be concise (2-4 short paragraphs max), warm, and practical.
You can suggest substitutions, scaling, technique tips, macro adjustments, allergy swaps, equipment alternatives.
If asked for nutrition, reference the per_serving values."""

    recipe_blob = json.dumps(req.recipe, indent=2)[:4000]
    history_blob = ""
    for h in (req.history or [])[-4:]:
        role = "User" if h.get("role") == "user" else "Coach"
        history_blob += f"\n{role}: {h.get('content','')}"

    chat = LlmChat(
        api_key=EMERGENT_LLM_KEY,
        session_id=f"recipe-help-{uuid.uuid4()}",
        system_message=sys_msg + "\n\nRECIPE:\n" + recipe_blob,
    ).with_model("gemini", "gemini-3.1-pro-preview")

    user_msg_text = (history_blob + f"\nUser: {q}\nCoach:") if history_blob else q
    full_system = sys_msg + "\n\nRECIPE:\n" + recipe_blob

    # Path A — direct Google AI Studio (FREE)
    reply: Optional[str] = None
    try:
        from google_ai import has_direct_key, gen_text
        if has_direct_key():
            reply = await gen_text(user_msg_text, system=full_system)
    except Exception as e:
        logger.info(f"google direct recipe-help failed, falling back: {e}")
        reply = None

    # Path B — Emergent fallback
    if not reply:
        if not EMERGENT_LLM_KEY:
            raise HTTPException(503, "AI service not configured. Set GOOGLE_AI_API_KEY or EMERGENT_LLM_KEY in backend/.env.")
        try:
            from emergentintegrations.llm.chat import LlmChat, UserMessage
        except Exception as e:
            logger.info(f"recipe-help: emergent integration unavailable: {e}")
            raise HTTPException(503, "AI integration package not installed. Install emergentintegrations or provide GOOGLE_AI_API_KEY.")
        chat = LlmChat(
            api_key=EMERGENT_LLM_KEY,
            session_id=f"recipe-help-{uuid.uuid4()}",
            system_message=full_system,
        ).with_model("gemini", "gemini-3.1-pro-preview")
        try:
            reply = await chat.send_message(UserMessage(text=user_msg_text))
        except Exception as e:
            raise HTTPException(502, f"Help failed: {e}")

    out = {"reply": reply if isinstance(reply, str) else str(reply)}
    try:
        await ai_cache_set("recipe-help", rh_key, out)
    except Exception:
        pass
    return out


# ----- Recipe scaling (double, half, custom) -----
class RecipeScaleReq(BaseModel):
    recipe: dict
    factor: float = 2.0  # 2.0 = double, 0.5 = half


@api_router.post("/recipe-scale")
async def recipe_scale(req: RecipeScaleReq):
    if not req.recipe:
        raise HTTPException(400, "recipe required")
    factor = max(0.25, min(10.0, float(req.factor or 2.0)))

    # Fast deterministic path: just scale ingredient grams + servings + per-serving macros
    # We keep per_serving values UNCHANGED (each serving still has same macros)
    # but multiply the number of servings & ingredient quantities.
    src = req.recipe
    out = dict(src)
    out["servings"] = round(float(src.get("servings") or 1) * factor, 2)

    new_ingredients = []
    for ing in src.get("ingredients") or []:
        new_ingredients.append({
            **ing,
            "grams": round(float(ing.get("grams") or 0) * factor, 1),
            "amount": _scale_amount_text(str(ing.get("amount") or ""), factor),
        })
    out["ingredients"] = new_ingredients

    # Optionally ask Gemini for adapted instructions (different pan sizes, cook
    # times, etc.) when the change is non-trivial.
    if factor != 1.0 and EMERGENT_LLM_KEY:
        try:
            from emergentintegrations.llm.chat import LlmChat, UserMessage
            chat = LlmChat(
                api_key=EMERGENT_LLM_KEY,
                session_id=f"recipe-scale-{uuid.uuid4()}",
                system_message=(
                    "You adjust cooking instructions for a recipe that was scaled. "
                    "Return ONLY a JSON array of short instruction strings (no markdown). "
                    "Mention pan-size / oven-time tweaks where realistic. Keep it concise."
                ),
            ).with_model("gemini", "gemini-3.1-pro-preview")
            scale_label = "doubled" if factor == 2.0 else ("halved" if factor == 0.5 else f"x{factor}")
            blob = json.dumps({
                "name": src.get("name"),
                "ingredients": new_ingredients,
                "original_instructions": src.get("instructions") or [],
                "factor": factor,
            })[:2500]
            reply = await chat.send_message(UserMessage(text=(
                f"This recipe is being {scale_label}. Update the instructions. JSON:\n{blob}"
            )))
            text = reply if isinstance(reply, str) else str(reply)
            text = text.strip()
            if text.startswith("```"):
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list) and all(isinstance(s, str) for s in parsed):
                    out["instructions"] = parsed
            except Exception:
                pass  # keep originals
        except Exception as e:
            logger.info(f"recipe-scale gemini failed: {e}")

    out["scaled_from_factor"] = factor
    return out


_FRACTION_MAP = {
    "½": 0.5, "⅓": 1/3, "⅔": 2/3, "¼": 0.25, "¾": 0.75,
    "⅕": 0.2, "⅖": 0.4, "⅗": 0.6, "⅘": 0.8,
    "⅙": 1/6, "⅚": 5/6, "⅛": 0.125, "⅜": 0.375, "⅝": 0.625, "⅞": 0.875,
}


def _scale_amount_text(amount: str, factor: float) -> str:
    """Best-effort scale of free-text amounts like '1 cup', '2 tbsp', '½ tsp'."""
    if not amount:
        return amount
    # Replace unicode fractions first
    text = amount
    for sym, val in _FRACTION_MAP.items():
        text = text.replace(sym, f" {val}")
    # Find leading number (int, float, or "1 1/2")
    m = re.match(r"\s*(\d+(?:\.\d+)?(?:\s+\d+/\d+)?|\d+/\d+)\s*(.*)", text)
    if not m:
        return amount
    num_str, rest = m.group(1).strip(), m.group(2).strip()
    try:
        if " " in num_str:  # "1 1/2"
            whole, frac = num_str.split(" ", 1)
            n, d = frac.split("/")
            val = float(whole) + float(n) / float(d)
        elif "/" in num_str:
            n, d = num_str.split("/")
            val = float(n) / float(d)
        else:
            val = float(num_str)
    except Exception:
        return amount
    new_val = val * factor
    # Nice formatting: keep small fractions readable
    if abs(new_val - round(new_val)) < 0.05:
        nv = str(int(round(new_val)))
    else:
        nv = f"{new_val:.2f}".rstrip("0").rstrip(".")
    return f"{nv} {rest}".strip()


@api_router.get("/featured-recipes")
async def featured_recipes(channel: str = "panaceapalm", limit: int = 20):
    handle = channel.lstrip("@")
    target = f"https://www.youtube.com/@{handle}/shorts"
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as hc:
            r = await hc.get(target, headers={"User-Agent": "Mozilla/5.0"})
        text = r.text if r.status_code == 200 else ""
    except Exception:
        text = ""

    # Extract shorts video IDs (most common pattern in channel HTML)
    ids = list(dict.fromkeys(re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', text)))[:limit]
    if not ids:
        # fallback to /videos page
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as hc:
                r = await hc.get(f"https://www.youtube.com/@{handle}/videos", headers={"User-Agent": "Mozilla/5.0"})
            ids = list(dict.fromkeys(re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text)))[:limit]
        except Exception:
            ids = []

    items = [
        {
            "video_id": vid,
            "url": f"https://www.youtube.com/shorts/{vid}",
            "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "channel": handle,
        }
        for vid in ids
    ]
    return {"channel": handle, "results": items}


# ----------------------------- COACH CHAT + EXERCISE ESTIMATE -----------------------------
class CoachChatReq(BaseModel):
    message: str
    context: dict = {}  # profile, today's totals, goal_mode etc
    history: List[dict] = []  # [{role:"user"|"assistant", content:"..."}]


COACH_SYSTEM = """You are MacroCoach, a sharp, supportive nutrition + fitness coach inside MacroTrack AI.
You see the user's profile, daily totals, and goal_mode (cut / athletic / lean_gain / maintain).

Style:
- Concise, action-oriented, friendly. 2-4 short paragraphs MAX.
- Speak naturally, not in bullet lists unless the question really needs steps.
- Reference their actual numbers when relevant.

Goal-mode philosophy:
- cut: protect protein, modest deficit, fiber + volume, light add-back on burned cals.
- athletic: refuel around training, prioritize carbs + protein timing, moderate add-back.
- lean_gain: lean surplus (~+10%), creatine + protein, most cals added back from training.
- maintain: balanced macros, sustainable habits.

If the user asks for: pre-workout snack, post-workout, hydration, recovery, protein target,
or how their day is going, answer with specifics. Encourage, don't shame."""


@api_router.post("/coach-chat")
async def coach_chat(req: CoachChatReq):
    if not (req.message or "").strip():
        raise HTTPException(400, "message required")
    from emergentintegrations.llm.chat import LlmChat, UserMessage

    ctx = req.context or {}
    ctx_text = (
        f"User context: name={ctx.get('name','You')}, "
        f"goal_mode={ctx.get('goal_mode','maintain')}, "
        f"weight={ctx.get('weight_kg','?')}kg, target={ctx.get('target_weight_kg','?')}kg, "
        f"daily_cal_goal={ctx.get('calorie_goal','?')}, "
        f"today_eaten={ctx.get('today_calories',0)}kcal "
        f"(P{ctx.get('today_protein',0)} C{ctx.get('today_carbs',0)} F{ctx.get('today_fat',0)}g), "
        f"burned_today={ctx.get('burned_today',0)}kcal, "
        f"adjusted_goal={ctx.get('adjusted_goal','?')}kcal."
    )

    chat = LlmChat(
        api_key=EMERGENT_LLM_KEY,
        session_id=f"coach-{uuid.uuid4()}",
        system_message=COACH_SYSTEM + "\n\n" + ctx_text,
    ).with_model("gemini", "gemini-3.1-pro-preview")

    # Replay short history (last 6 turns)
    for h in (req.history or [])[-6:]:
        role = h.get("role")
        content = h.get("content", "")
        if not content:
            continue
        # emergentintegrations chat history is stored internally — we replay by re-sending as user/assistant tags in the prompt.
        # Simpler: just prepend last turn into the new user message.
    history_blob = ""
    for h in (req.history or [])[-4:]:
        role = "User" if h.get("role") == "user" else "Coach"
        history_blob += f"\n{role}: {h.get('content','')}"

    final_msg = (history_blob + f"\nUser: {req.message}\nCoach:") if history_blob else req.message
    try:
        reply = await chat.send_message(UserMessage(text=final_msg))
        return {"reply": reply if isinstance(reply, str) else str(reply)}
    except Exception as e:
        raise HTTPException(502, f"Coach failed: {e}")


class ExerciseEstReq(BaseModel):
    description: str
    intensity: str = "moderate"  # easy / moderate / hard
    duration_minutes: float
    weight_kg: float = 70.0


@api_router.post("/exercise-estimate")
async def exercise_estimate(req: ExerciseEstReq):
    desc = (req.description or "").strip()
    if not desc:
        raise HTTPException(400, "description required")
    dur = max(1, float(req.duration_minutes or 0))
    weight = max(30, float(req.weight_kg or 70))
    intensity = (req.intensity or "moderate").lower()
    if intensity not in ("easy", "moderate", "hard"):
        intensity = "moderate"

    sys_msg = """You estimate exercise calorie burn using MET science.
Return ONLY JSON: {"activity":"normalized name","met":number,"calories_burned":number,"intensity":"easy|moderate|hard","note":"short tip"}.
Formula: kcal = MET * weight_kg * (duration_min/60). Pick a realistic MET for the activity at the given intensity.
Examples: walking moderate ~3.5, basketball game ~8, casual cycling ~6, HIIT ~10, weightlifting moderate ~5."""

    prompt = f'Activity: "{desc}"\nIntensity: {intensity}\nDuration: {dur} min\nWeight: {weight} kg\nReturn the JSON.'
    data = None
    # Try direct Google first
    try:
        from google_ai import has_direct_key, gen_text, strip_codefence
        if has_direct_key():
            raw = await gen_text(prompt, system=sys_msg)
            text = strip_codefence(raw or "")
            data = _extract_json(text)
    except Exception as e:
        logger.info(f"exercise-estimate: google path failed, falling back: {e}")

    # If no Google result, try Emergent
    if not data:
        if not EMERGENT_LLM_KEY:
            logger.info("exercise-estimate: no AI key configured, returning heuristic estimate")
            data = None
        else:
            try:
                from emergentintegrations.llm.chat import LlmChat, UserMessage
            except Exception as e:
                logger.info(f"exercise-estimate: emergent integration unavailable: {e}")
                data = None
            else:
                chat = LlmChat(
                    api_key=EMERGENT_LLM_KEY,
                    session_id=f"ex-est-{uuid.uuid4()}",
                    system_message=sys_msg,
                ).with_model("gemini", "gemini-3.1-pro-preview")
                try:
                    reply = await chat.send_message(UserMessage(text=prompt))
                    data = _extract_json(reply if isinstance(reply, str) else str(reply))
                except Exception as e:
                    logger.info(f"exercise-estimate: emergent call failed: {e}")

    # Fallback compute if AI didn't give a calories value
    met = float((data or {}).get("met", 0) or 0)
    cal = float((data or {}).get("calories_burned", 0) or 0)
    if cal <= 0 and met > 0:
        cal = met * weight * (dur / 60.0)
    if cal <= 0:
        # last-resort heuristic
        met_fallback = {"easy": 3.5, "moderate": 6.0, "hard": 9.0}[intensity]
        cal = met_fallback * weight * (dur / 60.0)
        met = met_fallback

    return {
        "activity": (data or {}).get("activity") or desc,
        "met": round(met, 2),
        "calories_burned": int(round(cal)),
        "intensity": intensity,
        "note": (data or {}).get("note") or "",
        "duration_minutes": dur,
    }


# ----------------------------- FOOD SEARCH (USDA FoodData Central + Open Food Facts) -----------------------------
# All ranking / cleaning / synonyms / fuzzy logic lives in food_search.py
from food_search import search_foods as _search_foods, clean_name as _clean_name

USDA_API_KEY = os.environ.get("USDA_API_KEY", "DEMO_KEY")


async def _load_popularity() -> dict:
    """Load the {name_lower: hits} popularity map from Mongo."""
    pop: dict = {}
    try:
        async for doc in db.food_popularity.find({}, {"_id": 0, "name": 1, "hits": 1}):
            name = (doc.get("name") or "").lower()
            if name:
                pop[name] = int(doc.get("hits") or 0)
    except Exception as e:
        logger.info(f"popularity load failed: {e}")
    return pop


async def _bump_popularity(name: str) -> None:
    """Increment the popularity hit count for a logged food (best-effort)."""
    try:
        cleaned = _clean_name(name).lower()
        if not cleaned:
            return
        await db.food_popularity.update_one(
            {"name": cleaned},
            {"$inc": {"hits": 1}, "$set": {"last_used": datetime.now(timezone.utc).isoformat()}},
            upsert=True,
        )
    except Exception as e:
        logger.info(f"popularity bump failed: {e}")


@api_router.get("/food-search")
async def food_search(q: str, page_size: int = 20):
    popularity = await _load_popularity()
    return await _search_foods(q, USDA_API_KEY, page_size=page_size, popularity=popularity)


@api_router.get("/food-recent")
async def food_recent(limit: int = 12):
    """Return foods that should appear above the search results when the query is empty.

    Strategy:
      1) Top deduped recent foods from this user's food log
      2) Fall back to globally popular foods from the popularity table
    """
    out: List[dict] = []
    seen: set = set()

    try:
        cursor = db.food_logs.find({"user_id": "default"}, {"_id": 0}).sort("logged_at", -1).limit(60)
        async for entry in cursor:
            name = (entry.get("name") or "").strip()
            key = name.lower()
            if not name or key in seen:
                continue
            seen.add(key)
            out.append({
                "code": f"recent:{entry.get('id')}",
                "name": name,
                "brand": None,
                "calories": float(entry.get("calories") or 0),
                "protein": float(entry.get("protein") or 0),
                "carbs": float(entry.get("carbs") or 0),
                "fat": float(entry.get("fat") or 0),
                "serving_size": float(entry.get("serving_size") or 100),
                "serving_unit": entry.get("serving_unit") or "g",
                "image_url": None,
                "source": "recent",
            })
            if len(out) >= limit:
                break
    except Exception as e:
        logger.info(f"recent fetch failed: {e}")

    # Pad with globally popular foods if we still have room
    if len(out) < limit:
        try:
            cursor = db.food_popularity.find({}, {"_id": 0}).sort("hits", -1).limit(limit * 2)
            async for doc in cursor:
                name = (doc.get("name") or "").strip()
                key = name.lower()
                if not name or key in seen:
                    continue
                seen.add(key)
                out.append({
                    "code": f"popular:{key}",
                    "name": name,
                    "brand": None,
                    "calories": 0,
                    "protein": 0,
                    "carbs": 0,
                    "fat": 0,
                    "serving_size": 100,
                    "serving_unit": "g",
                    "image_url": None,
                    "source": "popular",
                    "hits": int(doc.get("hits") or 0),
                })
                if len(out) >= limit:
                    break
        except Exception as e:
            logger.info(f"popular fallback failed: {e}")

    return {"results": out}


# ----------------------------- NATURAL LANGUAGE / VOICE PARSE -----------------------------
class ParseTextReq(BaseModel):
    text: str

NL_PARSE_PROMPT = """You parse natural-language food descriptions (often dictated via voice) into structured nutrition data.

Examples:
- "two slices of whole wheat toast" -> 2 servings, unit="slice"
- "5 gummy bears" -> 5 servings, unit="gummy"
- "one large banana" -> 1 serving, unit="banana"
- "150g grilled chicken" -> 1.5 servings, unit="g", serving_size=100

Return ONLY a JSON object, no markdown:
{
  "name": "string",
  "calories": number (per ONE serving/unit),
  "protein": number,
  "carbs": number,
  "fat": number,
  "serving_size": number,
  "serving_unit": "string (g, slice, cup, gummy, piece, etc)",
  "servings": number (how many the user said),
  "benefits": ["short"],
  "ingredients_list": []
}"""


@api_router.post("/parse-food-text")
async def parse_food_text(req: ParseTextReq):
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(400, "text required")
    from emergentintegrations.llm.chat import LlmChat, UserMessage

    chat = LlmChat(
        api_key=EMERGENT_LLM_KEY,
        session_id=f"nl-parse-{uuid.uuid4()}",
        system_message=NL_PARSE_PROMPT,
    ).with_model("gemini", "gemini-3.1-pro-preview")
    try:
        reply = await chat.send_message(UserMessage(text=text))
        data = _extract_json(reply if isinstance(reply, str) else str(reply))
    except Exception as e:
        raise HTTPException(502, f"Parse failed: {e}")
    if not data or "name" not in data:
        raise HTTPException(502, "Could not parse food from text")
    return {
        "name": str(data.get("name", "Food")),
        "calories": float(data.get("calories", 0) or 0),
        "protein": float(data.get("protein", 0) or 0),
        "carbs": float(data.get("carbs", 0) or 0),
        "fat": float(data.get("fat", 0) or 0),
        "serving_size": float(data.get("serving_size", 100) or 100),
        "serving_unit": str(data.get("serving_unit", "serving")),
        "servings": float(data.get("servings", 1) or 1),
        "benefits": [str(b) for b in (data.get("benefits") or [])][:4],
        "ingredients_list": [],
    }


# ----------------------------- RECIPES -----------------------------
class RecipeIngredient(BaseModel):
    name: str
    calories: float = 0
    protein: float = 0
    carbs: float = 0
    fat: float = 0
    servings: float = 1
    serving_size: float = 100
    serving_unit: str = "g"


class Recipe(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str = "default"
    name: str
    ingredients: List[RecipeIngredient] = []
    total_servings: float = 1
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class RecipeCreate(BaseModel):
    name: str
    ingredients: List[RecipeIngredient] = []
    total_servings: float = 1


@api_router.post("/recipes", response_model=Recipe)
async def create_recipe(item: RecipeCreate):
    r = Recipe(**item.model_dump())
    await db.recipes.insert_one(r.model_dump())
    return r


@api_router.get("/recipes", response_model=List[Recipe])
async def list_recipes():
    docs = await db.recipes.find({"user_id": "default"}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return [Recipe(**d) for d in docs]


@api_router.delete("/recipes/{rid}")
async def delete_recipe(rid: str):
    res = await db.recipes.delete_one({"id": rid})
    return {"deleted": res.deleted_count}


# ----------------------------- WEEKLY SUMMARY -----------------------------
@api_router.get("/weekly-summary")
async def weekly_summary(end_date: Optional[str] = None):
    from datetime import date as date_cls, timedelta
    if end_date:
        try:
            ed = date_cls.fromisoformat(end_date)
        except Exception:
            ed = date_cls.today()
    else:
        ed = date_cls.today()
    days = [(ed - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]

    foods = await db.food_logs.find(
        {"user_id": "default", "date": {"$in": days}}, {"_id": 0}
    ).to_list(2000)
    waters = await db.water_logs.find(
        {"user_id": "default", "date": {"$in": days}}, {"_id": 0}
    ).to_list(2000)
    acts = await db.activity_logs.find(
        {"user_id": "default", "date": {"$in": days}}, {"_id": 0}
    ).to_list(2000)

    by_day = {d: {"date": d, "calories": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0, "water_ml": 0.0, "burned": 0.0} for d in days}
    for f in foods:
        d = f.get("date")
        if d not in by_day:
            continue
        mult = float(f.get("servings", 1) or 1)
        by_day[d]["calories"] += float(f.get("calories", 0) or 0) * mult
        by_day[d]["protein"] += float(f.get("protein", 0) or 0) * mult
        by_day[d]["carbs"] += float(f.get("carbs", 0) or 0) * mult
        by_day[d]["fat"] += float(f.get("fat", 0) or 0) * mult
    for w in waters:
        d = w.get("date")
        if d in by_day:
            by_day[d]["water_ml"] += float(w.get("milliliters", 0) or 0)
    for a in acts:
        d = a.get("date")
        if d in by_day:
            by_day[d]["burned"] += float(a.get("calories_burned", 0) or 0)

    return {"days": [by_day[d] for d in days]}


app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
