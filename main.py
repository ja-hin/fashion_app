"""
AImageGen — single-file backend.
Run:  python main.py     (opens browser; DEMO mode if no AI key)

Consistency lock (same model+setup per product), charge-on-success wallet,
persistent shoots (Gallery/Logs/ZIP survive restart), Prompt Genie, admin panel.
"""
import os, json, uuid, time, random, threading, webbrowser, zipfile, re, csv, io, shutil
from io import BytesIO
from pathlib import Path
from datetime import datetime, date

import aiofiles
from fastapi import FastAPI, UploadFile, File, Form, Request, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, StreamingResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw

import config as cfg
import auth

VERSION = "0.4.4"
# CHANGELOG
#  0.4.4  Sequential Shoot No. (S0007) + editable shoot name (used in chip + filenames);
#         fixed "seed undefined" (job returns shoot no/seed); 8-model global list with strong
#         ethnic anchors + "don't copy reference person" + per-shoot variety; per-image scene
#         (backdrop/mood/lighting) on add-one & bulk; Genie in bulk; single-download forced
#         filename; shoot rename + single-image download endpoints. UI: results append right,
#         hero lock badge, add-card resets on generate, banner→hover+copy, smaller Genie+tooltip,
#         lightbox X near image + click-outside + next/prev, folder click-outside + next/prev,
#         centered nav, merged rail (thumbnail=edit). Generation core unchanged except model wording.
#  0.4.3  AImageGen rebrand; one-first flow (1 front hero, no slider); persistent shoots
#         (Gallery folders + Logs table + ZIP survive restart); Prompt Genie (free then
#         0.1cr, cap 5, admin-set, logged); per-image framing+aspect on add; batch planner;
#         flattened price to 1/image (Social/Catalog removed); extend+head-completion;
#         left/right pose variants; server-side logout; no backend name shown (says "AI").
#  0.4.2  Gender by category; hero head-crop fix; +3 edit retries; 25 editorial poses.
#  0.4.1  Soft "same model" wording; flagged fallback; Indian model; drag-drop; ZIP; filenames.
#  0.4.0  Edit-from-hero consistency; 0.3.0 lightbox/dual-scroll; 0.2.x retry/compositor-fix; 0.1 first app.

BASE = Path(__file__).parent
DATA = BASE/"data"; OUT = DATA/"outputs"; SHOOTS = DATA/"shoots"
for d in (OUT, SHOOTS): d.mkdir(parents=True, exist_ok=True)
STATE_FILE = DATA/"state.json"
LOG_FILE   = DATA/"logs.jsonl"

GEMINI_KEY = (cfg.GEMINI_API_KEY or "").strip()
PROVIDER   = "gemini" if GEMINI_KEY else "mock"

# --- Image engines --------------------------------------------------
# BASE = everything (poses, edits, imagine-model heroes).
# HERO = saved-model hero only — the one call where identity is decided.
# Reads config.py if the names are set there; otherwise uses these defaults.
BASE_MODEL_ID = getattr(cfg, "BASE_MODEL_ID", "gemini-3.1-flash-lite-image")
HERO_MODEL_ID = getattr(cfg, "HERO_MODEL_ID", "gemini-3.1-flash-image")

# ── persistent state (wallet + pricing + genie settings) ──────────────────────
def load_state():
    s = {}
    if STATE_FILE.exists():
        try: s = json.loads(STATE_FILE.read_text())
        except Exception: s = {}
    s.setdefault("balance", cfg.DEFAULT_BALANCE_IMAGES)
    s.setdefault("price_per_image", cfg.PRICE_PER_IMAGE)
    s.setdefault("genie_free", cfg.GENIE_FREE_PER_PROMPT)
    s.setdefault("genie_price", cfg.GENIE_PRICE_PER_IMPROVE)
    s.setdefault("genie_max", cfg.GENIE_MAX_PER_PROMPT)
    s.setdefault("shoot_seq", 0)
    s.setdefault("history", [])
    # Credits per generated image, by shoot mode × output resolution. Admin-editable.
    # Seeded from any earlier flat per-mode prices for the 1K row.
    _ci=s.get("cost_imagine",5); _cs=s.get("cost_saved",8)
    s.setdefault("prices", {
        "imagine": {"1K": _ci, "2K": _ci*2, "4K": _ci*4},
        "saved":   {"1K": _cs, "2K": _cs*2, "4K": _cs*4},
    })
    STATE_FILE.write_text(json.dumps(s, indent=2)); return s

def save_state(s): STATE_FILE.write_text(json.dumps(s, indent=2))
STATE = load_state()
_lock = threading.Lock()

# ── user accounts / sessions / per-user balance (auth.py + SQLite) ────────────
# Seeds one admin the first time (email below, password from config.ADMIN_PASSWORD).
ADMIN_EMAIL = getattr(cfg, "ADMIN_EMAIL", "admin@vdofy.app")
auth.init(DATA, default_balance=cfg.DEFAULT_BALANCE_IMAGES,
          seed_admin=(ADMIN_EMAIL, cfg.ADMIN_PASSWORD))
def price(): return STATE["price_per_image"]
def shoot_cost(opts, res="1K"):
    """Credits for one generated image, by shoot mode (saved vs imagine) × resolution."""
    mode = "saved" if (opts and opts.get("model_id")) else "imagine"
    res = res if res in ("1K","2K","4K") else "1K"
    pr = STATE.get("prices") or {}
    try:
        return float(pr[mode][res])
    except Exception:
        return float(STATE.get("price_per_image", 1))

# ── append-only event log (powers Logs tab) ───────────────────────────────────
def log_event(**row):
    row.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
    with _lock:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row)+"\n")

def read_logs():
    if not LOG_FILE.exists(): return []
    out=[]
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        try: out.append(json.loads(line))
        except Exception: pass
    return out

# ── what a call costs US in dollars ───────────────────────────────────────────
# Rates live in config.TOKEN_RATES_USD (USD per 1M tokens, per model). This is
# our own Google spend — separate from the credits we charge the user.
TOKEN_RATES_USD = getattr(cfg, "TOKEN_RATES_USD", {})
TOKEN_RATE_DEFAULT = getattr(cfg, "TOKEN_RATE_DEFAULT", {"in": 0.30, "out": 30.00})

def usd_cost(model_id, in_tok, out_tok):
    """USD spent on one AI call. Unknown model → default rate. Never raises."""
    try:
        rate = TOKEN_RATES_USD.get(model_id or "") or TOKEN_RATE_DEFAULT
        return round((int(in_tok or 0)  * float(rate.get("in", 0))
                    + int(out_tok or 0) * float(rate.get("out", 0))) / 1_000_000, 6)
    except Exception:
        return 0.0

def row_usd(r):
    """USD for a log row — stored value if present, else priced from its tokens
    so rows written before this column existed still show a cost."""
    v = r.get("usd")
    if v not in (None, ""):
        try: return float(v)
        except Exception: pass
    return usd_cost(r.get("ai_model"), r.get("in_tok"), r.get("out_tok"))

# ── per-thread token-usage capture (feeds the Logs tab) ───────────────────────
# Each generation runs in its own BackgroundTasks thread, so a threading.local
# safely holds the token counts from the last AI call until the surrounding
# log_event() records them. Best-effort — never breaks generation.
_usage = threading.local()
def _record_usage(model_id, resp):
    try:
        um = getattr(resp, "usage_metadata", None)
        pin = int(getattr(um, "prompt_token_count", 0) or 0)
        pout = int(getattr(um, "candidates_token_count", 0) or 0)
        tot = int(getattr(um, "total_token_count", 0) or 0) or (pin + pout)
        _usage.last = {"ai_model": model_id, "in_tok": pin, "out_tok": pout, "tot_tok": tot,
                       "usd": usd_cost(model_id, pin, pout)}
    except Exception:
        _usage.last = {"ai_model": model_id, "in_tok": 0, "out_tok": 0, "tot_tok": 0, "usd": 0.0}

def _pop_usage():
    u = getattr(_usage, "last", None)
    _usage.last = None
    return u or {}

# Requested output resolution for the current generation thread ("1K"/"2K"/"4K").
# gen_one_image sets it before producing; gemini_generate reads it. flash-lite
# only supports 1K, so gemini_generate upgrades to flash-image for 2K/4K.
_active = threading.local()

# ── libraries / prompt builders (ported, regression-guarded) ──────────────────
FRAMING = {"full_body":"full body head to toe","three_quarter":"three-quarter, head to mid-thigh",
           "knee_up":"knee-up","waist_up":"waist-up","portrait":"portrait, shoulders up","close_up":"chest-up crop"}
POSE_LIB = ["straight standing front","contrapposto, weight on one leg","one hand on hip",
            "both hands on waist","arms crossed","hands in pockets","one leg forward",
            "walking toward camera","side profile","leaning against a wall",
            "seated legs crossed","seated forward lean","back view"]
STYLES = {
 "european":     "a European/Western woman with fair-to-light skin and Caucasian features",
 "indian":       "an Indian woman with a fair, light wheatish complexion, dark brown eyes, dark hair and clearly Indian facial features",
 "east_asian":   "an East Asian woman with East-Asian features and fair-to-light skin",
 "southeast_asian":"a Southeast Asian woman with light-to-tan skin and Southeast-Asian features",
 "middle_eastern":"a Middle-Eastern woman with olive skin, dark hair and Middle-Eastern features",
 "african":      "a Black African woman with deep brown skin and African features",
 "latina":       "a Latina/Hispanic woman with tan-to-brown skin and Latin-American features",
 "diverse":      "a naturally diverse woman",
}
# small per-shoot variety so every new shoot is a different person of the chosen ethnicity
LOOKS = ["in her early 20s with long straight hair","in her mid 20s with wavy shoulder-length hair",
         "in her late 20s with a sleek low bun","around 30 with a short bob","in her 20s with long wavy hair",
         "in her 20s with a high ponytail","around 30 with natural curly hair","in her mid 20s with a center-part lob"]
# Male equivalent — kept separate so menswear never inherits a "her"-pronoun phrase from LOOKS.
MALE_LOOKS = ["in his early 20s with a short textured crop","in his mid 20s with a classic side part",
              "in his late 20s with a clean buzz cut","around 30 with short cropped hair and light stubble",
              "in his 20s with a tousled medium-length cut","in his 20s with a fade and neat short top",
              "around 30 with short natural curly hair","in his mid 20s with a slicked-back style"]
AR_SIZE = {"1:1":(1024,1024),"4:5":(1024,1280),"9:16":(864,1536),"3:4":(1080,1440),"16:9":(1536,864)}
KID_CATS = {"kidswear","kids"}
GENDER_BY_CAT={"menswear":"male","womenswear":"female","kidswear":"child","footwear":"female","accessory":"female"}

def style_phrase(style, gender, look):
    # strong, positive ethnic anchor; degrade gracefully for male/child by swapping the noun
    base = STYLES.get(style, STYLES["diverse"])
    if gender=="male":  base = base.replace(" woman "," man ").replace("Latina/Hispanic","Latino/Hispanic")
    txt = base
    if look and gender!="child": txt = f"{base}, {look}"
    return txt

def build_prompt(style, scene, framing, pose, category, recast, look="", from_onmodel=False):
    gender=GENDER_BY_CAT.get(category,"female")
    who=("a young child fashion model, age-appropriate and fully clothed" if gender=="child"
         else style_phrase(style, gender, look))
    frame=FRAMING.get(framing, FRAMING['three_quarter'])
    garment=("Keep the exact garment from the reference (colour, print, logo, cut, fabric) on the new model. "
             if recast else
             "Dress the model in the exact garment from the product reference — preserve colour, print, logo, neckline, cut, fabric. ")
    # When the reference is itself an on-model photo, force a brand-new model of the chosen ethnicity.
    # The reference photo's person must be treated as irrelevant — only the garment itself matters from
    # that photo. Stated plainly and repeated, since a single soft "do not copy" sentence wasn't reliably
    # overriding the strong visual signal of an actual photographed person.
    newmodel=("The reference image may show a person wearing this garment — IGNORE that person entirely. "
              "Their face, skin tone, body type, hair and identity are completely irrelevant and must NOT "
              "appear anywhere in the output. Generate a COMPLETELY DIFFERENT, brand-new model matching the "
              "ethnicity already specified above — only the garment itself (colour, print, logo, cut, fabric) "
              "should be taken from the reference image. " if from_onmodel else "")
    headroom=("Keep the model's entire head and hair within the frame with clear margin above — never crop the top of the head. ")
    return (f"Professional on-model fashion photo of {who}. {garment}{newmodel}{headroom}"
            f"Pose: {pose}. Framing: {frame}. {scene}. Photorealistic, e-commerce ready.")

def build_saved_model_hero_prompt(pose, framing, category, scene=""):
    """Dedicated prompt for the saved-model hero generation when using the
    front charsheet frame as hero_bytes. Two images are sent via produce():
      Image 1 (garment_bytes): the garment reference — take the clothing only
      Image 2 (front_frame / hero_bytes): the model's front-facing photo — take the person only

    Uses the documented Image 1/Image 2 numbered convention for disambiguation,
    with explicit weighting on both sides so neither role bleeds into the other."""
    frame=FRAMING.get(framing, FRAMING['three_quarter'])
    gender=GENDER_BY_CAT.get(category,"female")
    headroom="Keep the model's entire head and hair within the frame with clear margin above — never crop the top of the head. "
    child_note=("This is a child fashion model — keep the body proportions, height and age fully "
                "child-appropriate and consistent with the reference image, never adult-bodied. "
                if gender=="child" else "")
    return (
        "Image 1 is the garment reference — it shows the clothing to dress the model in. "
        "Take ONLY the garment from Image 1 (colour, print, logo, neckline, cut, fabric). "
        "If Image 1 shows a person wearing the garment, that person carries zero identity weight — "
        "ignore their face, skin tone, body type and hair entirely. "
        "Image 2 is the model reference — it shows the exact person who must appear in the output. "
        "Take ONLY the person's identity from Image 2 (face, skin tone, body type, hair). "
        "The clothing shown in Image 2 carries zero garment weight — ignore it entirely; "
        "the model must wear the garment from Image 1, not the clothing visible in Image 2. "
        + child_note + headroom +
        f"Pose: {pose}. Framing: {frame}. {scene}. Ultra-photorealistic, 4k, e-commerce ready."
    )

def build_pose_prompt(pose, framing, new_scene=""):
    p=pose.lower()
    if any(k in p for k in ["close","portrait","detail","head shot","headshot"]):
        shot="Move the camera nearer for a chest-up crop that still shows the garment clearly."
    elif "back" in p:
        shot=("Show the back of the same model and garment. IMPORTANT: do not copy the front "
              "print onto the back — if no back design is known, the back of the garment is plain.")
    else:
        frame=FRAMING.get(framing, FRAMING['three_quarter'])
        shot=f"Change only the pose and camera framing to: {pose}. Framing: {frame}."
    # default = keep same background; if a new scene is requested, change ONLY the background/lighting
    if new_scene:
        bg=(f"Change the background and lighting to: {new_scene}. Keep the same model, the same garment and its "
            "print/details exactly the same.")
    else:
        bg=("Keep the same model, the same garment and its print/details, and the same background, lighting and colour grade.")
    return ("This is a professional fashion e-commerce photograph of a model wearing a garment. "
            f"{bg} {shot} Photorealistic, natural anatomy, seamless, product-page ready.")

HEAD_COMPLETE_PROMPT = (
    "This is an on-model fashion photograph. If the model's head or face is missing, cut off, or cropped "
    "at the top of the frame, generate a complete, realistic head and hair that match the body, skin tone, "
    "lighting and pose, with natural space above the hair. If the head is already fully visible, return the "
    "image unchanged. Keep the garment, body, pose and background exactly the same. Photorealistic, seamless at the neck.")

# ── providers ─────────────────────────────────────────────────────────────────
def _grad(w,h,seed):
    random.seed(seed)
    top=(random.randint(150,225),random.randint(140,215),random.randint(135,210))
    bot=tuple(max(0,c-45) for c in top)
    base=Image.new("RGB",(w,h),top); ov=Image.new("RGB",(w,h),bot)
    mask=Image.new("L",(w,h)); [mask.putpixel((0,y),int(255*y/h)) for y in range(h)]
    return Image.composite(ov,base,mask.resize((w,h)))

def mock_generate(prompt, seed, ar, pose):
    w,h=AR_SIZE.get(ar,(1024,1280))
    img=_grad(w,h,seed or 1); d=ImageDraw.Draw(img); cx=w//2
    d.ellipse([cx-95,70,cx+95,260],fill=(228,206,190))
    d.rectangle([cx-160,260,cx+160,h-40],fill=(236,236,236))
    d.text((28,26),f"DEMO · {pose}\nseed {seed} · {ar}",fill=(25,25,25))
    buf=BytesIO(); img.save(buf,"JPEG",quality=92); return buf.getvalue()

def gemini_generate(prompt, garment_bytes, hero_bytes, seed, ar, allow_revealing, model_id=None):
    from google import genai
    from google.genai import types
    client=genai.Client(api_key=GEMINI_KEY)
    parts=[]
    if garment_bytes: parts.append(types.Part.from_bytes(data=garment_bytes,mime_type="image/jpeg"))
    if hero_bytes:    parts.append(types.Part.from_bytes(data=hero_bytes,mime_type="image/jpeg"))
    parts.append(types.Part.from_text(text=prompt))
    safety=[types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT",threshold="BLOCK_ONLY_HIGH")] if allow_revealing else None
    cfg_kwargs=dict(response_modalities=["IMAGE","TEXT"],temperature=1.0,
                    seed=seed or None,safety_settings=safety)
    # flash-lite only supports 1K output; 2K/4K require the flash-image model.
    _img_size=getattr(_active,"image_size",None)
    _model=model_id or BASE_MODEL_ID
    if _img_size in ("2K","4K") and _model==BASE_MODEL_ID:
        _model=HERO_MODEL_ID
    # Apply the chosen aspect ratio + output resolution. Guarded so an older SDK
    # without these ImageConfig fields falls back to default behaviour.
    try:
        _ic={}
        if ar: _ic["aspect_ratio"]=ar
        if _img_size: _ic["image_size"]=_img_size
        if _ic: cfg_kwargs["image_config"]=types.ImageConfig(**_ic)
    except Exception:
        pass
    resp=client.models.generate_content(model=_model,contents=parts,
        config=types.GenerateContentConfig(**cfg_kwargs))
    _record_usage(_model, resp)
    if not resp or not resp.candidates: raise ValueError("AI: no result")
    c=resp.candidates[0]; fin=str(getattr(c,'finish_reason',''))
    if c.content is None or "SAFETY" in fin or "OTHER" in fin: raise ValueError(f"blocked ({fin})")
    for p in c.content.parts:
        if getattr(p,"inline_data",None) and p.inline_data.mime_type.startswith("image/"):
            return p.inline_data.data
    raise ValueError("AI: no image")

def gemini_generate_multiref(prompt, ref_images_bytes, ar=None, tries=3):
    """Variant of gemini_generate for a variable-length list of reference images
    (2-6), used by the Character Sheet feature. Live Gemini only — no mock fallback
    by design (model-identity work requires the real model, per product decision)."""
    if PROVIDER != "gemini":
        raise ValueError("Character sheet generation requires a live Gemini API key — not available in demo mode.")
    from google import genai
    from google.genai import types
    last=None
    for attempt in range(tries):
        try:
            client=genai.Client(api_key=GEMINI_KEY)
            parts=[types.Part.from_bytes(data=b,mime_type="image/jpeg") for b in ref_images_bytes]
            parts.append(types.Part.from_text(text=prompt))
            cfg_kwargs=dict(response_modalities=["IMAGE","TEXT"],temperature=1.0)
            try:
                if ar: cfg_kwargs["image_config"]=types.ImageConfig(aspect_ratio=ar)
            except Exception:
                pass
            resp=client.models.generate_content(model="gemini-3.1-flash-lite-image",contents=parts,
                config=types.GenerateContentConfig(**cfg_kwargs))
            _record_usage("gemini-3.1-flash-lite-image", resp)
            if not resp or not resp.candidates: raise ValueError("AI: no result")
            c=resp.candidates[0]; fin=str(getattr(c,'finish_reason',''))
            if c.content is None or "SAFETY" in fin or "OTHER" in fin: raise ValueError(f"blocked ({fin})")
            for p in c.content.parts:
                if getattr(p,"inline_data",None) and p.inline_data.mime_type.startswith("image/"):
                    return p.inline_data.data
            raise ValueError("AI: no image")
        except Exception as e:
            last=e; msg=str(e)
            if ("IMAGE_OTHER" in msg or "429" in msg or "RESOURCE_EXHAUSTED" in msg) and attempt<tries-1:
                time.sleep(3*(attempt+1)); continue
            raise
    raise last

def build_charsheet_prompt(gender, ethnicity_style, num_input_refs=2):
    identity_note = ("This is a child fashion model — keep the body proportions, height and age fully "
                      "child-appropriate and consistent with the reference image(s), never adult-bodied."
                      if gender == "child" else "")
    sparse_note = ""
    if num_input_refs < 4:
        eth_hint = STYLES.get(ethnicity_style, "").split(" with ")[0] if ethnicity_style else ""
        sparse_note = (f"Only {num_input_refs} reference image(s) were provided, so some panels show angles not "
                        f"directly visible in the references — for those, infer a consistent, plausible continuation "
                        f"of the same person's face and body" +
                        (f", consistent with being {eth_hint}" if eth_hint else "") +
                        ". Do not invent a different-looking person.")

    intro_lines = [
        "Generate a single image containing a 2x3 character reference sheet (2 columns, 3 rows, 6 equal panels, "
        "no gaps, no borders, no captions) of the same person shown in the attached reference image(s) — "
        "preserve their exact face, skin tone, body type, hair and identity exactly as shown in the references.",
    ]
    if identity_note: intro_lines.append(identity_note)
    if sparse_note: intro_lines.append(sparse_note)
    intro_lines.append(
        "Dress them in a simple neutral outfit (plain fitted top, neutral denim or trousers) so this sheet is "
        "reusable as a reference for any future garment."
    )

    panels = [
        "Panel 1 is the front view: body facing the camera directly (0°), full body head to feet, arms "
        "relaxed at sides.",
        "Panel 2 is the back view: body rotated a full 180°, completely facing away from the camera, back "
        "of the head and back of the outfit visible, full body head to feet.",
        "Panel 3 is the left side, knee-up: body rotated a full 90° so the camera sees the model's left "
        "side dead-on, nose and toes both pointing to the same side, cropped from the knees up (not full "
        "body, not a close-up — a knee-up crop).",
        "Panel 4 is the right side, knee-up: body rotated a full 90° in the opposite direction from panel "
        "3, so the camera sees the model's right side dead-on (a mirror of panel 3), cropped from the knees "
        "up (not full body, not a close-up — a knee-up crop).",
        "Panel 5 is a close-up, front-facing: a tight close-up crop of the shoulders and head only, face "
        "directly toward the camera, no body below the shoulders visible.",
        "Panel 6 is a close-up at a 45° rotation: a tight close-up crop of the shoulders and head only, "
        "body and face rotated about 45° from the camera (a soft diagonal turn, clearly different from "
        "panel 5's straight-on close-up), no body below the shoulders visible.",
    ]

    requirements = [
        "Make each panel clearly and visibly different from all the others in framing and camera angle — "
        "panels 1-2 are full body, panels 3-4 are knee-up crops from opposite sides, panels 5-6 are tight "
        "shoulders-and-head close-ups at two different angles. Do not let any two panels end up as the same "
        "shot.",
        "CRITICAL: the image must contain absolutely no text, letters, words, labels, captions, watermarks "
        "or typography of any kind anywhere in the image, including under or over any panel — only "
        "photographic content.",
        "Keep consistent studio lighting, a plain light grey or white background, and the same model identity "
        "across all six panels.",
        "IMPORTANT — draw a solid, deliberate, pure black dividing line about 6-8 pixels wide between every "
        "row and every column, separating all six panels from each other and from the outer edge of the "
        "image. These black dividing lines must be straight, fully opaque, and clearly visible against the "
        "light background — this is intentional grid styling, not a mistake to avoid. The six panels must "
        "otherwise be equal-sized rectangles.",
        "Ultra-photorealistic, 4k, e-commerce ready.",
    ]

    return (
        "\n\n".join(intro_lines)
        + "\n\nFill the six panels, left-to-right then top-to-bottom, with these exact views:\n\n"
        + "\n".join(panels)
        + "\n\n" + "\n".join(requirements)
    )

# Per-angle descriptions for the 6-individual-image charsheet approach.
# Each maps to one Gemini call, one focused prompt, one real hi-res photo.
CHARSHEET_SINGLE_POSES = [
    ("front",
     "full body, head to feet, body facing the camera directly (0°), arms relaxed at sides",
     "4:5"),
    ("back",
     "full body, head to feet, body rotated a full 180° facing completely away from the camera — back of the head and back of the outfit clearly visible",
     "4:5"),
    ("left side (knee-up)",
     "body rotated a full 90° so the camera sees the model's left side dead-on, nose and toes pointing to the same side, cropped from the knees up — not full body, not a close-up",
     "4:5"),
    ("right side (knee-up)",
     "body rotated a full 90° in the opposite direction so the camera sees the model's right side dead-on, cropped from the knees up — a mirror of the left-side shot",
     "4:5"),
    ("close-up (front)",
     "tight close-up portrait from the chest/shoulders up only, face and shoulders directly toward the camera — no body below the shoulders visible",
     "4:5"),
    ("close-up (45°)",
     "tight close-up portrait from the chest/shoulders up only, face and shoulders rotated about 45° from the camera — clearly different from the straight-on close-up",
     "4:5"),
]

def build_charsheet_single_prompt(pose_desc, gender, ethnicity_style):
    """Prompt for ONE angle of the 6-individual-image charsheet approach.
    Uses the same proven single-reference-photo + pose-description pattern
    as the working 'Use in new shoot' identity anchor."""
    child_note = ("This is a child fashion model — keep the body proportions, height and age "
                  "child-appropriate and consistent with the reference image, never adult-bodied. "
                  if gender == "child" else "")
    return (
        "Image 1 is the model reference — it shows the exact person to generate. "
        "Copy their face, skin tone, body type, hair and identity precisely from Image 1. "
        "Dress them in a simple neutral outfit (plain fitted top, neutral denim or trousers) — "
        "ignore whatever clothing is visible in Image 1; only their physical identity matters from it. "
        + child_note +
        f"Pose and framing: {pose_desc}. "
        "Plain light grey or white studio background, consistent soft commercial lighting. "
        "CRITICAL: absolutely no text, letters, words, labels, numbers or captions anywhere in the image. "
        "Ultra-photorealistic, 4k, e-commerce ready."
    )

def compose_display_grid(frame_bytes_list):
    """Assembles 6 individual hi-res frame images into a single 2x3 display
    grid image for the model folder view. Resizes each frame to a consistent
    cell size first, then tiles them 2 columns x 3 rows with a thin black
    separator line. Returns JPEG bytes of the composite grid."""
    COLS, ROWS = 2, 3
    CELL_W, CELL_H = 400, 533  # ~4:5 per cell; grid = 800x1599
    SEP = 4  # black separator px
    grid_w = CELL_W * COLS + SEP * (COLS + 1)
    grid_h = CELL_H * ROWS + SEP * (ROWS + 1)
    grid = Image.new("RGB", (grid_w, grid_h), (0, 0, 0))  # black = separator colour
    for idx, fb in enumerate(frame_bytes_list):
        row, col = divmod(idx, COLS)
        cell = Image.open(BytesIO(fb)).convert("RGB").resize((CELL_W, CELL_H), Image.LANCZOS)
        x = SEP + col * (CELL_W + SEP)
        y = SEP + row * (CELL_H + SEP)
        grid.paste(cell, (x, y))
    buf = BytesIO()
    grid.save(buf, "JPEG", quality=92)
    return buf.getvalue()

def _find_dark_bands(brightness_list, min_len=2, dark_thresh=60):
    """Given a list of average-brightness values (one per row or column), find
    contiguous bands where brightness stays below dark_thresh for at least
    min_len consecutive entries. Returns a list of (start, end) index tuples."""
    bands = []
    start = None
    for i, v in enumerate(brightness_list):
        if v < dark_thresh:
            if start is None: start = i
        else:
            if start is not None and i - start >= min_len:
                bands.append((start, i))
            start = None
    if start is not None and len(brightness_list) - start >= min_len:
        bands.append((start, len(brightness_list)))
    return bands

def _detect_grid_lines(img, rows, cols):
    """Try to find the deliberate black separator lines the prompt asks for.
    Scans full-width row averages and full-height column averages; a true
    separator shows up as a band that is dark across (almost) its ENTIRE
    width/height, which distinguishes it from a dark garment or dark hair
    (which is only dark in a localized horizontal/vertical region, not the
    full span). Returns (row_bands, col_bands, h, w) where each band is the
    raw (start, end) pixel extent of a detected separator line — letting the
    caller crop just outside the line rather than through its middle — or
    None if detection didn't find the expected number of internal lines."""
    gray = img.convert("L")
    w, h = gray.size
    px = gray.load()

    # Full-row / full-column brightness averages (sampled every few px for speed on large images).
    step = max(1, min(w, h) // 600)
    row_avg = []
    for y in range(h):
        sample = [px[x, y] for x in range(0, w, step)]
        row_avg.append(sum(sample) / len(sample))
    col_avg = []
    for x in range(w):
        sample = [px[x, y] for y in range(0, h, step)]
        col_avg.append(sum(sample) / len(sample))

    row_bands = _find_dark_bands(row_avg)
    col_bands = _find_dark_bands(col_avg)

    # We expect (rows-1) internal horizontal separators and (cols-1) internal
    # vertical separators, ignoring any band touching the very edge (an outer
    # border is fine but isn't one of the panel dividers we need).
    inner_row_bands = [b for b in row_bands if b[0] > 2 and b[1] < h - 2]
    inner_col_bands = [b for b in col_bands if b[0] > 2 and b[1] < w - 2]
    if len(inner_row_bands) != rows - 1 or len(inner_col_bands) != cols - 1:
        return None
    return inner_row_bands, inner_col_bands, h, w

def slice_grid(image_bytes, rows=3, cols=2):
    """Slice a generated grid image into rows*cols equal panels, left-to-right
    then top-to-bottom. Returns a list of JPEG bytes, len == rows*cols.

    Primary method: detect the deliberate black separator lines the generation
    prompt asks for, and crop exactly on them — this avoids the bleed/misalignment
    seen with a naive even-split, since Gemini's actual panel boundaries aren't
    always at mathematically perfect thirds/halves.

    Fallback: if line detection doesn't find exactly the expected number of
    separators (e.g. Gemini didn't render them clearly, or they're too faint),
    falls back to the original even-split crop so the feature still works,
    just without the precision improvement."""
    img = Image.open(BytesIO(image_bytes)).convert("RGB")
    w, h = img.size

    detected = _detect_grid_lines(img, rows, cols)
    if detected:
        row_line_bands, col_line_bands, _h, _w = detected
        margin = 2  # extra px past the detected line edge, to clear any anti-aliasing
        # Build boundaries: start, then each line's leading edge (-margin) closes the
        # previous panel, and the line's trailing edge (+margin) opens the next panel.
        row_bounds = [0]
        for b in row_line_bands:
            row_bounds.append(b[0] - margin)   # end of panel before this line
            row_bounds.append(b[1] + margin)   # start of panel after this line
        row_bounds.append(h)
        col_bounds = [0]
        for b in col_line_bands:
            col_bounds.append(b[0] - margin)
            col_bounds.append(b[1] + margin)
        col_bounds.append(w)
    else:
        row_bounds_simple = [round(h * r / rows) for r in range(rows + 1)]
        col_bounds_simple = [round(w * c / cols) for c in range(cols + 1)]
        row_bounds = row_bounds_simple
        col_bounds = col_bounds_simple

    out = []
    if detected:
        # row_bounds/col_bounds now alternate [panel_start, panel_end, panel_start, panel_end, ...]
        row_pairs = [(row_bounds[i], row_bounds[i+1]) for i in range(0, len(row_bounds)-1, 2)]
        col_pairs = [(col_bounds[i], col_bounds[i+1]) for i in range(0, len(col_bounds)-1, 2)]
        for ry0, ry1 in row_pairs:
            for cx0, cx1 in col_pairs:
                tile = img.crop((cx0, ry0, cx1, ry1))
                buf = BytesIO(); tile.save(buf, "JPEG", quality=92)
                out.append(buf.getvalue())
    else:
        for r in range(rows):
            for c in range(cols):
                box = (col_bounds[c], row_bounds[r], col_bounds[c+1], row_bounds[r+1])
                tile = img.crop(box)
                buf = BytesIO(); tile.save(buf, "JPEG", quality=92)
                out.append(buf.getvalue())
    return out

def genie_text(user_text):
    """Improve a pose/scene prompt. Constrained so it never changes the model/identity."""
    if PROVIDER=="mock":
        base=(user_text or "a natural pose").rstrip(". ")
        return base+", cinematic soft light, sharp focus on the garment, editorial composition, natural confident expression."
    from google import genai
    from google.genai import types
    client=genai.Client(api_key=GEMINI_KEY)
    sysmsg=("Rewrite the user's text into a single vivid fashion pose/scene description for a photo. "
            "Only describe pose, framing, mood, lighting and setting. Keep the SAME model and SAME garment. "
            "Never add other people, never change the person's identity. One or two sentences, no preamble.")
    r=client.models.generate_content(model="gemini-3.1-flash-lite-image",
        contents=[types.Part.from_text(text=sysmsg+"\n\nUser: "+(user_text or ""))])
    _record_usage("gemini-3.1-flash-lite-image", r)
    return (getattr(r,"text","") or "").strip() or user_text

def resize_input(b):
    try:
        img=Image.open(BytesIO(b)).convert("RGB")
    except Exception:
        raise HTTPException(400, "Could not read that image. Please upload a JPG, PNG, WebP or AVIF file.")
    w,h=img.size
    if max(w,h)>cfg.MAX_IMG_PX:
        sc=cfg.MAX_IMG_PX/max(w,h); img=img.resize((int(w*sc),int(h*sc)),Image.LANCZOS)
    buf=BytesIO(); img.save(buf,"JPEG",quality=92); return buf.getvalue()

def looks_headless(b):
    """Best-effort: True if the uploaded on-model photo seems to be missing/cropped at the head.
    Conservative — only flags when the top-centre band has body content but no skin/face tone."""
    try:
        img=Image.open(BytesIO(b)).convert("RGB"); img.thumbnail((360,480)); w,h=img.size
        cx0,cx1=int(w*0.30),int(w*0.70)
        bg=img.getpixel((4,4))
        def diff(p,q): return abs(p[0]-q[0])+abs(p[1]-q[1])+abs(p[2]-q[2])
        # content top in centre
        content_top=None
        for y in range(h):
            row=[img.getpixel((x,y)) for x in range(cx0,cx1,4)]
            if sum(1 for p in row if diff(p,bg)>45) > len(row)*0.25: content_top=y; break
        if content_top is None: return False
        # skin in the top 30% centre band?
        skin=0; tot=0
        for y in range(content_top, int(h*0.32)):
            for x in range(cx0,cx1,4):
                p=img.getpixel((x,y)); tot+=1
                if p[0]>120 and p[0]>=p[1]>=p[2] and (p[0]-p[2])>12 and sum(p)>250: skin+=1
        if tot==0: return True
        # content present near top but very little skin → likely shoulders/garment, head cropped
        return (skin/tot) < 0.06
    except Exception:
        return False

# ── in-memory + persisted shoots ──────────────────────────────────────────────
jobs={}; PRODUCTS={}
def uniq(): return uuid.uuid4().hex[:6]
def safe_name(t): return re.sub(r'[^A-Za-z0-9]+','_',(t or 'image')).strip('_').lower()[:48]

def shoot_no_str(n): return "S"+str(int(n or 0)).zfill(4)
def shoot_prefix(ctx):
    nm=(ctx.get("name") or "").strip()
    return safe_name(nm) if nm else shoot_no_str(ctx.get("no",0))

def save_shoot(pid):
    ctx=PRODUCTS.get(pid)
    rec={k:ctx.get(k) for k in ("pdir","garment_path","seed","opts","hero_path","manifest","created","no","name","look")}
    (SHOOTS/f"{pid}.json").write_text(json.dumps(rec, indent=2))

def _basename_any_os(p):
    """Extract just the filename from a path string, regardless of whether it
    was originally saved with Windows backslashes or POSIX forward slashes —
    pathlib.Path(...).name only understands the separator convention of the
    OS it's currently running on, so a Windows-saved path read on Linux (or
    vice versa) would otherwise come back as one unsplit blob instead of the
    real filename."""
    return str(p).replace("\\", "/").rsplit("/", 1)[-1]

def load_shoots():
    for f in SHOOTS.glob("*.json"):
        try:
            rec=json.loads(f.read_text()); pid=f.stem
            # Re-anchor any stored path to the CURRENT app folder's data/outputs/{pid}.
            # Old shoots may carry an absolute path baked in from wherever the app
            # used to live (a different machine, a renamed/moved folder, an older
            # version directory) — if the app folder ever moves, those stale
            # absolute paths would otherwise point at a location that no longer
            # exists, silently breaking "continue shoot" for every pre-existing
            # shoot (new files get written to the wrong place, or fail outright).
            # Only the filename portion is ever meaningful; rebuild everything
            # relative to this process's real OUT/pid, regardless of what was saved.
            pdir = OUT/pid
            pdir.mkdir(parents=True, exist_ok=True)
            if rec.get("pdir"): rec["pdir"] = str(pdir)
            if rec.get("garment_path"): rec["garment_path"] = str(pdir/_basename_any_os(rec["garment_path"]))
            if rec.get("hero_path"): rec["hero_path"] = str(pdir/_basename_any_os(rec["hero_path"]))
            PRODUCTS[pid]=rec
            rec.setdefault("created", datetime.now().isoformat(timespec="seconds"))
            rec.setdefault("manifest", [])
            rec.setdefault("no", 0); rec.setdefault("name",""); rec.setdefault("look","")
        except Exception: pass
load_shoots()

def produce(prompt, garment_bytes, hero_bytes, seed, ar, allow_rev, pose, tries=3, retry_block=True, model_id=None):
    last=None
    for a in range(tries):
        try:
            if PROVIDER=="gemini":
                return gemini_generate(prompt, garment_bytes, hero_bytes, seed, ar, allow_rev, model_id)
            return mock_generate(prompt, seed, ar, pose)
        except Exception as e:
            last=e; msg=str(e)
            _transient = "429" in msg or "RESOURCE_EXHAUSTED" in msg
            _block = "IMAGE_OTHER" in msg
            if (_transient or (_block and retry_block)) and a<tries-1:
                time.sleep(3*(a+1)); continue
            raise
    raise last

def gen_one_image(job, pid, pose, is_hero, framing=None, aspect=None, head_complete=False, scene=None, settings=None, resolution=None):
    ctx=PRODUCTS[pid]; opts=ctx["opts"]; seed=ctx["seed"]; look=ctx.get("look","")
    ar=aspect or opts["aspect"]; fr=framing or opts["framing"]
    # Per-pose resolution override, else the shoot's resolution, else 1K.
    _res=(resolution or opts.get("resolution") or "1K")
    _active.image_size=_res
    cost=shoot_cost(opts, _res); category=opts["category"]
    allow_rev=opts.get("allow_revealing",False) and category not in KID_CATS
    recast=opts["input_family"]=="recast"
    prefix=shoot_prefix(ctx)
    garment_bytes=Path(ctx["garment_path"]).read_bytes()
    hero_bytes=Path(ctx["hero_path"]).read_bytes() if (ctx.get("hero_path") and not is_hero) else None
    owner=opts.get("owner")
    if auth.get_balance(owner) < cost:
        job["results"].append({"pose":pose,"error":"Insufficient balance"}); job["done"]+=1; return

    def _save_and_charge(raw, warn=None, status="success", attempt=None, seed_used=None, model_override=None):
        fname=f"{'hero' if is_hero else 'pose'}_{uniq()}.jpg"
        (Path(ctx['pdir'])/fname).write_bytes(raw)
        if is_hero: ctx["hero_path"]=str(Path(ctx['pdir'])/fname)
        _st=settings or {}
        ctx.setdefault("manifest",[]).append({"file":fname,"pose":pose,
            "aspect":ar or "","framing":fr or "",
            "backdrop":_st.get("backdrop","") or "","mood":_st.get("mood","") or "","lighting":_st.get("lighting","") or ""})
        url=f"/outputs/{pid}/{fname}"
        auth.adjust_balance(owner, -cost)                # per-user wallet
        with _lock:
            STATE["history"].insert(0,{"t":datetime.now().strftime("%H:%M:%S"),"pose":pose,"cost":cost,"img":url})
            save_state(STATE)
        save_shoot(pid)
        _row=dict(type="image", pid=pid, seed=(seed_used if seed_used is not None else seed), pose=pose, category=category,
                  model=(model_override or opts.get("style","-")), status=("fallback" if warn else status),
                  cost=cost, file=f"{prefix}_{safe_name(pose)}.jpg", img=url, user=opts.get("owner_email","-"))
        _row.update(_pop_usage())
        if attempt is not None: _row["attempt"]=attempt
        log_event(**_row)
        res={"pose":pose,"img":url,"cost":cost}
        if warn: res["warn"]=warn
        job["results"].append(res)

    def _produce_anchored(prompt, g_bytes, h_bytes):
        # Saved-model-anchored generation. On IMAGE_OTHER, reseed and retry the
        # SAME reference (identity preserved) up to 3 attempts; never swap to an
        # imagined model. Returns (raw, winning_seed, attempt) or None if all block.
        _mid=opts.get("model_id","-")
        # Hero shot uses the stronger flash-image model; extra poses use the
        # lighter flash-lite model to save cost.
        _ai_model = HERO_MODEL_ID if is_hero else BASE_MODEL_ID
        for _att in range(1,4):
            _sd = ctx["seed"] if _att==1 else random.randint(1,2_000_000_000)
            try:
                _raw=produce(prompt, g_bytes, h_bytes, _sd, ar, allow_rev, pose, retry_block=False, model_id=_ai_model)
                if _sd!=ctx["seed"]: ctx["seed"]=_sd; save_shoot(pid)
                return (_raw, _sd, _att)
            except Exception as _e:
                if "IMAGE_OTHER" in str(_e):
                    log_event(type="image", pid=pid, seed=_sd, pose=pose, category=category,
                              model=_mid, status="blocked_attempt", attempt=_att, cost=0, file="-", error=str(_e))
                    continue
                raise
        log_event(type="image", pid=pid, seed=ctx["seed"], pose=pose, category=category,
                  model=_mid, status="blocked_hardfail", attempt=3, cost=0, file="-")
        return None

    _ANCHOR_FAIL_MSG="Couldn't place this garment on your saved model — try a different garment photo or retry."

    try:
        if head_complete and hero_bytes is None and ctx.get("hero_path"):
            hero_bytes=Path(ctx["hero_path"]).read_bytes()
        if head_complete:
            raw=produce(HEAD_COMPLETE_PROMPT, None, hero_bytes, seed, ar, allow_rev, pose)
            _save_and_charge(raw); return
        if is_hero and opts.get("model_id"):
            import models as _models
            front_frame = _models.latest_charsheet_front_frame(opts["model_id"])
            if front_frame is None:
                job["results"].append({"pose":pose,"error":"Selected model has no character sheet — generate one first."})
                job["done"]+=1; return
            _res=_produce_anchored(build_saved_model_hero_prompt(pose,fr,category,scene=opts.get("scene","")),
                                   garment_bytes, front_frame)
            if _res is None:
                job["results"].append({"pose":pose,"error":_ANCHOR_FAIL_MSG})
            else:
                _raw,_wsd,_wat=_res
                _save_and_charge(_raw, seed_used=_wsd, attempt=_wat, model_override=opts.get("model_id"))
        elif is_hero or hero_bytes is None:
            raw=produce(build_prompt(opts["style"],opts["scene"],fr,pose,category,recast,look=look,from_onmodel=True),
                        garment_bytes, None, seed, ar, allow_rev, pose)
            _save_and_charge(raw)
        else:
            if opts.get("model_id"):
                _res=_produce_anchored(build_pose_prompt(pose, fr, new_scene=(scene or "")), None, hero_bytes)
                if _res is None:
                    job["results"].append({"pose":pose,"error":_ANCHOR_FAIL_MSG})
                else:
                    _raw,_wsd,_wat=_res
                    _save_and_charge(_raw, seed_used=_wsd, attempt=_wat, model_override=opts.get("model_id"))
            else:
                try:
                    raw=produce(build_pose_prompt(pose, fr, new_scene=(scene or "")), None, hero_bytes, seed, ar, allow_rev, pose, tries=3)
                    _save_and_charge(raw)
                except Exception as e:
                    if "IMAGE_OTHER" in str(e):
                        if recast:
                            log_event(type="image", pid=pid, seed=seed, pose=pose, category=category,
                                      model=opts.get("style","-"), status="blocked", cost=0, file="-", error=str(e))
                            job["results"].append({"pose":pose,"error":"This garment can't be re-cast onto a new model. Try the on-model or Extend option instead."})
                        else:
                            raw=produce(build_prompt(opts["style"],opts["scene"],fr,pose,category,recast,look=look,from_onmodel=True),
                                        garment_bytes, None, seed, ar, allow_rev, pose)
                            _save_and_charge(raw, warn="model may vary (consistency fallback)")
                    else:
                        raise
    except Exception as e:
        msg=str(e)
        nice="This pose couldn't be generated right now — tap Retry." if "blocked" in msg else msg
        log_event(type="image", pid=pid, seed=seed, pose=pose, category=category,
                  model=opts.get("model_id") or opts.get("style","-"), status="error", cost=0, file="-", error=msg)
        job["results"].append({"pose":pose,"error":nice})
    job["done"]+=1

def run_product(job_id, garment_bytes, opts):
    job=jobs[job_id]
    pid=uuid.uuid4().hex[:8]; pdir=OUT/pid; pdir.mkdir(parents=True,exist_ok=True)
    gpath=pdir/"garment.jpg"; gpath.write_bytes(garment_bytes)
    seed=random.randint(1,2_000_000_000)
    with _lock:
        STATE["shoot_seq"]=int(STATE.get("shoot_seq",0))+1; no=STATE["shoot_seq"]; save_state(STATE)
    _gender_for_look=GENDER_BY_CAT.get(opts.get("category",""),"female")
    look=("" if _gender_for_look=="child" else random.choice(MALE_LOOKS if _gender_for_look=="male" else LOOKS))
    PRODUCTS[pid]={"pdir":str(pdir),"garment_path":str(gpath),"seed":seed,"opts":opts,"no":no,"name":"","look":look,
                   "hero_path":None,"manifest":[],"created":datetime.now().isoformat(timespec="seconds")}
    ctx=PRODUCTS[pid]
    job["seed"]=seed; job["no"]=no; job["shoot"]=shoot_no_str(no)
    if opts["input_family"]=="extend":
        hname=f"hero_{uniq()}.jpg"; (pdir/hname).write_bytes(garment_bytes)
        ctx["hero_path"]=str(pdir/hname); ctx["manifest"].append({"file":hname,"pose":"uploaded base"})
        save_shoot(pid)
        if looks_headless(garment_bytes):
            gen_one_image(job, pid, "head completed", is_hero=True, head_complete=True)
        else:
            log_event(type="image", pid=pid, seed=seed, pose="uploaded base", category=opts["category"],
                      model=opts.get("style","-"), status="uploaded", cost=0, file=f"{shoot_no_str(no)}_uploaded_base.jpg")
            job["results"].append({"pose":"uploaded base","img":f"/outputs/{pid}/{hname}","cost":0})
            job["done"]+=1
    else:
        gen_one_image(job, pid, "standing front", is_hero=True)
    job["status"]="done"; job["product_id"]=pid
    save_shoot(pid)

def run_one(job_id, pid, pose, framing, aspect, scene=None, settings=None, resolution=None):
    gen_one_image(jobs[job_id], pid, pose, is_hero=False, framing=framing, aspect=aspect, scene=scene, settings=settings, resolution=resolution)
    jobs[job_id]["status"]="done"; jobs[job_id]["product_id"]=pid

def run_batch(job_id, pid, rows):
    job=jobs[job_id]
    for r in rows:
        _res=r.get("resolution") if r.get("resolution") in ("1K","2K","4K") else None
        gen_one_image(job, pid, r.get("pose") or "pose", is_hero=False,
                      framing=r.get("framing"), aspect=r.get("aspect"), scene=r.get("scene") or None,
                      settings={"backdrop":r.get("backdrop","") or "","mood":r.get("mood","") or "","lighting":r.get("lighting","") or ""},
                      resolution=_res)
        time.sleep(0.3 if PROVIDER=="mock" else 2)
    job["status"]="done"; job["product_id"]=pid

# ── app ───────────────────────────────────────────────────────────────────────
app=FastAPI(title="AImageGen")
app.mount("/outputs",StaticFiles(directory=str(OUT)),name="outputs")
(BASE/"static").mkdir(exist_ok=True)
app.mount("/static",StaticFiles(directory=str(BASE/"static")),name="static")

SESSION_COOKIE = "vd_session"
def current_user(req): return auth.user_by_token(req.cookies.get(SESSION_COOKIE,""))
def current_uid(req):
    u=current_user(req); return u["id"] if u else None
def authed(req): return current_user(req) is not None
def is_admin(req):
    u=current_user(req); return bool(u and u["is_admin"])
def _shoot_owner(pid):
    return (PRODUCTS.get(pid) or {}).get("opts",{}).get("owner")
def owns(req, pid):
    """True if the current user owns this shoot (admins own everything)."""
    u=current_user(req)
    if not u: return False
    return bool(u["is_admin"]) or _shoot_owner(pid)==u["id"]

@app.get("/",response_class=HTMLResponse)
async def landing():
    # Public marketing homepage. The studio app itself lives at /app.
    async with aiofiles.open(BASE/"templates"/"aimagegen-v3.html",encoding="utf-8") as f: return await f.read()

@app.get("/app",response_class=HTMLResponse)
async def studio():
    async with aiofiles.open(BASE/"templates"/"index.html",encoding="utf-8") as f: return await f.read()

@app.get("/logo-black.png")
async def _logo_black(): return FileResponse(BASE/"templates"/"logo-black.png", media_type="image/png")
@app.get("/logo-white.png")
async def _logo_white(): return FileResponse(BASE/"templates"/"logo-white.png", media_type="image/png")

def _set_session(resp, uid):
    tok=auth.create_session(uid)
    resp.set_cookie(SESSION_COOKIE, tok, httponly=True, max_age=604800, samesite="lax")
    return resp

@app.post("/auth/signup")
async def signup(email:str=Form(...), name:str=Form(""), password:str=Form(...)):
    uid, err = auth.signup(email, name, password)
    if err: raise HTTPException(400, err)
    return _set_session(JSONResponse({"ok":True}), uid)

@app.post("/auth/login")
async def login(email:str=Form(...), password:str=Form(...)):
    u=auth.login(email, password)
    if not u: raise HTTPException(401, "Wrong email or password.")
    if not u.get("active", True): raise HTTPException(403, "Your account is paused. Please contact an admin.")
    return _set_session(JSONResponse({"ok":True,"admin":u["is_admin"]}), u["id"])

@app.post("/auth/logout")
async def logout(request:Request):
    auth.destroy_session(request.cookies.get(SESSION_COOKIE,""))
    r=JSONResponse({"ok":True}); r.delete_cookie(SESSION_COOKIE); return r

@app.get("/api/me")
async def me(request:Request):
    u=current_user(request)
    if not u: return {"authed":False}
    return {"authed":True,"admin":u["is_admin"],"provider":PROVIDER,"version":VERSION,
            "name":u["name"],"email":u["email"],
            "balance":u["balance"],"price":STATE["price_per_image"],
            "styles":list(STYLES.keys()),"prices":STATE.get("prices",{}),
            "genie":{"free":STATE["genie_free"],"price":STATE["genie_price"],"max":STATE["genie_max"]}}

@app.post("/api/admin/topup")
async def topup(request:Request, user_id:str=Form(...), images:float=Form(...)):
    if not is_admin(request): raise HTTPException(403,"Admin only")
    newb=auth.adjust_balance(user_id, images)
    if newb is None: raise HTTPException(404,"User not found")
    return {"balance":newb,"user_id":user_id}

@app.get("/api/admin/users")
async def admin_users(request:Request):
    if not is_admin(request): raise HTTPException(403,"Admin only")
    return {"users":auth.list_users()}

@app.post("/api/recharge")
async def recharge(request:Request, images:float=Form(...)):
    me=current_user(request)
    if not me: raise HTTPException(401,"Not authenticated")
    if images<=0: raise HTTPException(400,"Enter an amount greater than zero.")
    newb=auth.adjust_balance(me["id"], images)
    return {"balance":newb}

@app.post("/api/admin/user/role")
async def admin_user_role(request:Request, user_id:str=Form(...), is_admin:int=Form(...)):
    me=current_user(request)
    if not (me and me["is_admin"]): raise HTTPException(403,"Admin only")
    if user_id==me["id"] and not is_admin: raise HTTPException(400,"You can't remove your own admin access.")
    auth.set_admin(user_id, bool(is_admin))
    return {"ok":True}

@app.post("/api/admin/user/active")
async def admin_user_active(request:Request, user_id:str=Form(...), active:int=Form(...)):
    me=current_user(request)
    if not (me and me["is_admin"]): raise HTTPException(403,"Admin only")
    if user_id==me["id"] and not active: raise HTTPException(400,"You can't pause your own account.")
    auth.set_active(user_id, bool(active))
    return {"ok":True}

@app.post("/api/admin/user/delete")
async def admin_user_delete(request:Request, user_id:str=Form(...)):
    me=current_user(request)
    if not (me and me["is_admin"]): raise HTTPException(403,"Admin only")
    if user_id==me["id"]: raise HTTPException(400,"You can't delete your own account.")
    auth.delete_user(user_id)
    return {"ok":True}

@app.post("/api/admin/settings")
async def admin_settings(request:Request,
        genie_price:float=Form(...), prices:str=Form("")):
    if not is_admin(request): raise HTTPException(403,"Admin only")
    with _lock:
        STATE["genie_price"]=genie_price
        if prices:
            try:
                p=json.loads(prices)
                if isinstance(p,dict):
                    cur=STATE.get("prices") or {}
                    for mode in ("imagine","saved"):
                        m=p.get(mode) or {}
                        cur.setdefault(mode,{})
                        for r in ("1K","2K","4K"):
                            if r in m and m[r] not in ("",None):
                                cur[mode][r]=float(m[r])
                    STATE["prices"]=cur
            except Exception: pass
        save_state(STATE)
    return {"ok":True,"prices":STATE.get("prices",{})}

@app.post("/api/generate")
async def generate(request:Request, background:BackgroundTasks,
        garment:UploadFile=File(...), style:str=Form("european"), category:str=Form("womenswear"),
        backdrop:str=Form("studio seamless"), lighting:str=Form("soft bright commercial"),
        mood:str=Form("clean"), aspect:str=Form("4:5"), framing:str=Form("three_quarter"),
        input_family:str=Form("garment_in"), allow_revealing:bool=Form(False), model_id:str=Form(""),
        resolution:str=Form("1K")):
    me=current_user(request)
    if not me: raise HTTPException(401,"Not authenticated")
    resolution=resolution if resolution in ("1K","2K","4K") else "1K"
    model_id=(model_id or "").strip()
    if model_id:
        import models as _models
        rec=_models._load(model_id)
        if not rec: raise HTTPException(404,"Selected model not found")
        if not any(r.get("charsheet")=="grid" for r in rec.get("refs",[])):
            raise HTTPException(400,"Selected model has no character sheet yet — generate one before using it in a shoot.")
    data=resize_input(await garment.read())
    job_id=uuid.uuid4().hex[:8]
    jobs[job_id]={"status":"running","total":1,"done":0,"results":[]}
    opts={"style":style,"category":category,
          "scene":f"{backdrop} background, {lighting} lighting, {mood} mood",
          "aspect":aspect,"framing":framing,"input_family":input_family,"allow_revealing":allow_revealing,
          "model_id":model_id,"resolution":resolution,"owner":me["id"],"owner_email":me["email"]}
    background.add_task(run_product,job_id,data,opts)
    return {"job_id":job_id,"total":1,"provider":PROVIDER}

@app.post("/api/product/{pid}/one")
async def product_one(pid:str, request:Request, background:BackgroundTasks,
                      pose:str=Form(""), custom:str=Form(""), framing:str=Form(""), aspect:str=Form(""),
                      backdrop:str=Form(""), mood:str=Form(""), lighting:str=Form(""), resolution:str=Form("")):
    if not authed(request): raise HTTPException(401,"Not authenticated")
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    label=(custom or "").strip() or (pose or "").strip() or "standing front"
    resolution=resolution if resolution in ("1K","2K","4K") else None
    scene=None
    if backdrop or mood or lighting:
        scene=f"{backdrop or 'studio seamless'} background, {lighting or 'soft bright commercial'} lighting, {mood or 'clean'} mood"
    job_id=uuid.uuid4().hex[:8]
    jobs[job_id]={"status":"running","total":1,"done":0,"results":[]}
    background.add_task(run_one, job_id, pid, label, framing or None, aspect or None, scene,
                        {"backdrop":backdrop,"mood":mood,"lighting":lighting}, resolution)
    return {"job_id":job_id}

@app.post("/api/product/{pid}/batch")
async def product_batch(pid:str, request:Request, background:BackgroundTasks, rows:str=Form(...)):
    if not authed(request): raise HTTPException(401,"Not authenticated")
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    try: parsed=json.loads(rows)
    except Exception: raise HTTPException(400,"Bad rows")
    for r in parsed:
        if r.get("backdrop") or r.get("mood") or r.get("lighting"):
            r["scene"]=f"{r.get('backdrop') or 'studio seamless'} background, {r.get('lighting') or 'soft bright commercial'} lighting, {r.get('mood') or 'clean'} mood"
    job_id=uuid.uuid4().hex[:8]
    jobs[job_id]={"status":"running","total":len(parsed),"done":0,"results":[]}
    background.add_task(run_batch, job_id, pid, parsed)
    return {"job_id":job_id,"total":len(parsed)}

@app.post("/api/product/{pid}/rename")
async def product_rename(pid:str, request:Request, name:str=Form("")):
    if not authed(request): raise HTTPException(401,"Not authenticated")
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    PRODUCTS[pid]["name"]=(name or "").strip()[:60]; save_shoot(pid)
    return {"ok":True,"name":PRODUCTS[pid]["name"],"prefix":shoot_prefix(PRODUCTS[pid])}

@app.get("/api/product/{pid}/file/{fname}")
async def product_file(pid:str, fname:str, request:Request):
    if not authed(request): raise HTTPException(401,"Not authenticated")
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    ctx=PRODUCTS[pid]; fname=Path(fname).name
    fp=Path(ctx["pdir"])/fname
    if not fp.exists(): raise HTTPException(404,"File not found")
    pose=next((m["pose"] for m in ctx.get("manifest",[]) if m["file"]==fname), "image")
    dl=f"{shoot_prefix(ctx)}_{safe_name(pose)}.jpg"
    return FileResponse(str(fp), filename=dl, media_type="image/jpeg",
                        headers={"Content-Disposition":f'attachment; filename="{dl}"'})

@app.post("/api/genie")
async def genie(request:Request, prompt:str=Form(""), uses:int=Form(0)):
    me=current_user(request)
    if not me: raise HTTPException(401,"Not authenticated")
    per=STATE["genie_price"]
    charged=0.0
    if per>0:
        newb=auth.adjust_balance(me["id"], -per, allow_negative=False)
        if newb is None: raise HTTPException(402,"Insufficient balance for Genie")
        charged=per
    bal=auth.get_balance(me["id"])
    try: improved=genie_text(prompt)
    except Exception:
        improved=(prompt or "").rstrip(". ")+", editorial composition, soft cinematic light."
    log_event(type="genie", pid="-", seed="-", pose="(prompt improve)", category="-",
              model="-", status=("paid" if charged else "free"), cost=charged,
              file=(prompt[:60]+" → "+improved[:60]), user=me["email"], **_pop_usage())
    return {"improved":improved,"charged":charged,"balance":bal,
            "next_charged":(per>0),"capped":False}

@app.get("/api/product/{pid}/zip")
async def product_zip(pid:str, request:Request):
    if not authed(request): raise HTTPException(401,"Not authenticated")
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    ctx=PRODUCTS[pid]; prefix=shoot_prefix(ctx); used={}
    buf=BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        for it in ctx.get("manifest",[]):
            fp=Path(ctx["pdir"])/it["file"]
            if not fp.exists(): continue
            base=f"{prefix}_{safe_name(it['pose'])}"; used[base]=used.get(base,0)+1
            arc=f"{base}.jpg" if used[base]==1 else f"{base}_{used[base]}.jpg"
            z.write(fp, arcname=arc)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{prefix}_shoot.zip"'})

@app.get("/api/gallery")
async def gallery(request:Request, q:str=""):
    me=current_user(request)
    if not me: raise HTTPException(401)
    q=(q or "").lower().strip()
    items=[]
    for pid,ctx in PRODUCTS.items():
        man=ctx.get("manifest",[])
        if not man: continue
        if not me["is_admin"] and ctx.get("opts",{}).get("owner")!=me["id"]: continue
        thumb=ctx.get("hero_path")
        thumb_url=f"/outputs/{pid}/{Path(thumb).name}" if thumb else f"/outputs/{pid}/{man[0]['file']}"
        created=ctx.get("created","")
        no=ctx.get("no",0); nm=(ctx.get("name") or "").strip()
        rec={"pid":pid,"seed":ctx["seed"],"no":no,"shoot":shoot_no_str(no),"name":nm,
             "title":nm or shoot_no_str(no),"created":created,"date":created[:10],
             "count":len(man),"thumb":thumb_url,
             "category":ctx["opts"].get("category",""),"model":ctx["opts"].get("style","")}
        hay=(str(ctx["seed"])+" "+rec["category"].lower()+" "+nm.lower()+" "+rec["shoot"].lower()+" "+
             " ".join(m["pose"] for m in man).lower()+" "+created)
        if q and q not in hay: continue
        items.append(rec)
    items.sort(key=lambda r:r["created"], reverse=True)
    groups={}
    today=date.today().isoformat()
    for r in items:
        lbl="Today" if r["date"]==today else r["date"]
        groups.setdefault(lbl,[]).append(r)
    return {"groups":[{"date":k,"items":v} for k,v in groups.items()]}

@app.get("/api/product/{pid}/images")
async def product_images(pid:str, request:Request):
    if not authed(request): raise HTTPException(401)
    if pid not in PRODUCTS: raise HTTPException(404)
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    ctx=PRODUCTS[pid]; prefix=shoot_prefix(ctx)
    imgs=[{"pose":m["pose"],"url":f"/outputs/{pid}/{m['file']}",
           "dlurl":f"/api/product/{pid}/file/{m['file']}",
           "dl":f"{prefix}_{safe_name(m['pose'])}.jpg"} for m in ctx.get("manifest",[])]
    no=ctx.get("no",0); nm=(ctx.get("name") or "").strip()
    return {"pid":pid,"seed":ctx["seed"],"no":no,"shoot":shoot_no_str(no),"name":nm,
            "title":nm or shoot_no_str(no),"images":imgs}

@app.get("/api/product/{pid}/resume")
async def product_resume(pid:str, request:Request):
    # Returns everything the Generate view needs to rehydrate a saved shoot:
    # hero + poses (with per-image settings) + the locked context.
    if not authed(request): raise HTTPException(401)
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    ctx=PRODUCTS[pid]; opts=ctx.get("opts",{}) or {}
    hero_file=Path(ctx["hero_path"]).name if ctx.get("hero_path") else None
    hero_exists=bool(ctx.get("hero_path") and Path(ctx["hero_path"]).exists())
    imgs=[]
    for m in ctx.get("manifest",[]):
        fp=Path(ctx["pdir"])/m["file"]
        if not fp.exists(): continue
        imgs.append({"file":m["file"],"pose":m.get("pose","image"),
                     "img":f"/outputs/{pid}/{m['file']}",
                     "is_hero":(hero_file==m["file"]),
                     "aspect":m.get("aspect","") or "","framing":m.get("framing","") or "",
                     "backdrop":m.get("backdrop","") or "","mood":m.get("mood","") or "","lighting":m.get("lighting","") or ""})
    no=ctx.get("no",0); nm=(ctx.get("name") or "").strip()
    return {"pid":pid,"seed":ctx.get("seed"),"no":no,"shoot":shoot_no_str(no),
            "name":nm,"title":nm or shoot_no_str(no),"style":opts.get("style",""),
            "hero_exists":hero_exists,"images":imgs}

@app.delete("/api/product/{pid}/image/{filename}")
async def delete_image(pid:str, filename:str, request:Request):
    # Real delete: removes the image from disk + the shoot manifest, then persists.
    # So it disappears from the results view, the Gallery folder and the ZIP.
    if not authed(request): raise HTTPException(401)
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    ctx=PRODUCTS[pid]; filename=Path(filename).name
    # Protect the hero — it holds the shoot's locked model; deleting it would break poses.
    if ctx.get("hero_path") and Path(ctx["hero_path"]).name==filename:
        raise HTTPException(400,"Cannot delete the hero image (it holds the shoot's locked model).")
    man=ctx.get("manifest",[])
    newman=[m for m in man if m.get("file")!=filename]
    if len(newman)==len(man): raise HTTPException(404,"Image not found in this shoot")
    ctx["manifest"]=newman
    try:
        fp=Path(ctx["pdir"])/filename
        if fp.exists(): fp.unlink()
    except Exception:
        pass
    save_shoot(pid)
    return {"ok":True,"file":filename}

@app.delete("/api/product/{pid}")
async def delete_product(pid:str, request:Request):
    # Real delete of a whole shoot: removes its output folder (every image),
    # the saved shoot record on disk and the in-memory context. Irreversible.
    if not authed(request): raise HTTPException(401)
    if pid not in PRODUCTS: raise HTTPException(404,"Unknown shoot")
    if not owns(request, pid): raise HTTPException(403,"Not your shoot")
    ctx=PRODUCTS.pop(pid)
    try:
        pdir=Path(ctx.get("pdir") or (OUT/pid))
        if pdir.exists(): shutil.rmtree(pdir, ignore_errors=True)
    except Exception:
        pass
    try:
        rec=SHOOTS/f"{pid}.json"
        if rec.exists(): rec.unlink()
    except Exception:
        pass
    return {"ok":True,"pid":pid}

@app.get("/api/logs")
async def logs(request:Request, frm:str="", to:str="", q:str="", model:str=""):
    me=current_user(request)
    if not me: raise HTTPException(401)
    rows=read_logs(); q=(q or "").lower()
    mine=None if me["is_admin"] else me["email"]   # non-admins see only their own rows
    out=[]
    for r in rows:
        if mine is not None and r.get("user")!=mine: continue
        d=r.get("ts","")[:10]
        if frm and d<frm: continue
        if to and d>to: continue
        if q and q not in json.dumps(r).lower(): continue
        out.append(r)
    out.reverse()
    # distinct AI models available (for the filter dropdown), before applying it
    ai_models=sorted({r.get("ai_model") for r in out if r.get("ai_model")})
    if model:
        out=[r for r in out if r.get("ai_model")==model]
    shown=out[:1000]
    # Backfill a viewable image URL for rows that predate the stored `img` field,
    # by matching the row's pose against the shoot's manifest files still on disk.
    for r in shown:
        if r.get("type")!="image": continue
        ctx=PRODUCTS.get(r.get("pid") or "")
        if not ctx: continue
        if not r.get("shoot"): r["shoot"]=shoot_no_str(ctx.get("no",0))
        if not r.get("img"):
            for m in ctx.get("manifest",[]):
                if m.get("pose")==r.get("pose") and (Path(ctx["pdir"])/m["file"]).exists():
                    r["img"]=f"/outputs/{r['pid']}/{m['file']}"; break
    # Dollar cost of each shown row (priced from tokens when not stored on the row).
    for r in shown:
        if r.get("tot_tok") or r.get("in_tok") or r.get("out_tok"): r["usd"]=row_usd(r)
    imgs=[r for r in out if r.get("type")=="image" and r.get("status")!="uploaded"]
    return {"rows":shown,"models":ai_models,
            "summary":{"images":len(imgs),
                       "credits":round(sum(float(r.get("cost",0)) for r in out),2),
                       "genie":sum(1 for r in out if r.get("type")=="genie"),
                       "tokens":sum(int(r.get("tot_tok",0) or 0) for r in out),
                       "usd":round(sum(row_usd(r) for r in out),4)}}

@app.get("/api/logs/export")
async def logs_export(request:Request):
    if not authed(request): raise HTTPException(401)
    rows=read_logs()
    buf=io.StringIO(); w=csv.writer(buf)
    w.writerow(["timestamp","type","seed","pose","category","model","status","cost",
                "ai_model","input_tokens","output_tokens","total_tokens","cost_usd","file"])
    for r in rows:
        _has_tok = r.get("tot_tok") or r.get("in_tok") or r.get("out_tok")
        w.writerow([r.get("ts",""),r.get("type",""),r.get("seed",""),r.get("pose",""),
                    r.get("category",""),r.get("model",""),r.get("status",""),r.get("cost",""),
                    r.get("ai_model",""),r.get("in_tok",""),r.get("out_tok",""),r.get("tot_tok",""),
                    (f"{row_usd(r):.6f}" if _has_tok else ""),
                    r.get("file","")])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
        headers={"Content-Disposition":'attachment; filename="aimagegen_logs.csv"'})

@app.get("/api/job/{jid}")
async def job(jid:str, request:Request):
    u=current_user(request)
    if not u: raise HTTPException(401)
    if jid not in jobs: raise HTTPException(404)
    j=jobs[jid]; return {**j,"balance":u["balance"]}

# ── Saved Models (Stage 1) — handlers live in models.py ───────────────────────
import models as _models
_models.register(app)
app.mount("/models", StaticFiles(directory=str(_models.MODELS_DIR)), name="models")

if __name__=="__main__":
    import uvicorn
    # Aspect-ratio control needs google-genai >= 1.40 (ImageConfig). Surface it
    # at startup so a too-old SDK doesn't silently ignore the chosen ratio.
    _ar_ok=False
    if PROVIDER=="gemini":
        try:
            from google.genai import types as _t
            _ar_ok=hasattr(_t,"ImageConfig")
        except Exception:
            _ar_ok=False
    _ar_msg=("ON" if _ar_ok else "OFF — run: pip install -U google-genai") if PROVIDER=="gemini" else "n/a (demo)"
    print("\n"+"="*54+f"\n  AImageGen  v{VERSION}   |   provider: {PROVIDER.upper()}"+
          ("  (DEMO — no key)" if PROVIDER=="mock" else "")+
          f"\n  Admin login : {ADMIN_EMAIL}   (password from config.ADMIN_PASSWORD)"+
          f"\n  Aspect ratio control : {_ar_msg}"+
          f"\n  URL: http://localhost:{cfg.PORT}\n"+"="*54+"\n")
    threading.Thread(target=lambda:(time.sleep(1.4),webbrowser.open(f"http://localhost:{cfg.PORT}")),daemon=True).start()
    uvicorn.run("main:app",host="0.0.0.0",port=cfg.PORT,reload=False,log_level="warning")
