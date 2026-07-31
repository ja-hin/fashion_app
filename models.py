"""
AImageGen — Saved Models (Stage 1: save + view)
Self-contained router + storage. Plugged into main via:
    import models
    app.include_router(models.router)
    app.mount("/models", StaticFiles(directory=str(models.MODELS_DIR)))
References are COPIED into data/models/{id}/ so a model survives deletion of
its source shoot.
"""
import json, uuid, shutil
from pathlib import Path
from datetime import datetime
from fastapi import Request, HTTPException, Form

# Same data dir as main.py (BASE/"data"); derived from file path so we never
# need to import main at load time (avoids a circular import).
MODELS_DIR = Path(__file__).resolve().parent / "data" / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)


def _all_records():
    out = []
    for d in MODELS_DIR.glob("*"):
        if not d.is_dir(): continue
        rec = _load(d.name)
        if rec: out.append(rec)
    return out

def _find_by_pid(pid):
    for rec in _all_records():
        if rec.get("source_pid") == pid:
            return rec
    return None

def _name_taken(name, owner=None, exclude_mid=None):
    n = name.strip().lower()
    if not n: return False
    for rec in _all_records():
        if exclude_mid and rec["id"] == exclude_mid: continue
        if owner is not None and rec.get("owner") != owner: continue
        if rec.get("name", "").strip().lower() == n: return True
    return False


def _auth(req):
    import main
    if not main.authed(req):
        raise HTTPException(401, "Not authenticated")

def _me(req):
    """Return the current user dict, or 401."""
    import main
    u = main.current_user(req)
    if not u:
        raise HTTPException(401, "Not authenticated")
    return u

def _can_see(u, rec):
    """A user may see/use their own models; admins see all. Legacy models with
    no owner are visible to admins only."""
    return bool(u.get("is_admin")) or (rec or {}).get("owner") == u["id"]

def _owned(req, mid):
    """Load a model the current user is allowed to touch: (rec, user).
    401 if not logged in, 404 if missing, 403 if it isn't theirs."""
    u = _me(req)
    rec = _load(mid)
    if not rec:
        raise HTTPException(404, "Model not found")
    if not _can_see(u, rec):
        raise HTTPException(403, "This model belongs to another user.")
    return rec, u

def _mpath(mid): return MODELS_DIR / mid
def _mjson(mid): return _mpath(mid) / "model.json"

def _load(mid):
    f = _mjson(mid)
    if not f.exists(): return None
    try: return json.loads(f.read_text())
    except Exception: return None

def _save(mid, rec):
    _mpath(mid).mkdir(parents=True, exist_ok=True)
    _mjson(mid).write_text(json.dumps(rec, indent=2))

def _primary_file(rec):
    for r in rec.get("refs", []):
        if r.get("primary"): return r["file"]
    return rec["refs"][0]["file"] if rec.get("refs") else None

def latest_charsheet_grid_bytes(mid):
    """Returns the raw bytes of a model's most recent character-sheet grid
    image, or None if the model has no character sheet yet. 'Most recent' is
    defined the same way the model-folder UI defines it — the last grid ref
    in array order, since character-sheet batches are always appended, never
    reordered."""
    rec = _load(mid)
    if not rec: return None
    grids = [r for r in rec.get("refs", []) if r.get("charsheet") == "grid"]
    if not grids: return None
    latest = grids[-1]
    fp = _mpath(mid) / latest["file"]
    return fp.read_bytes() if fp.exists() else None

def latest_charsheet_front_frame(mid):
    """Returns bytes of the FRONT frame from the model's latest character-sheet
    batch, or None if the model has no character sheet. A single clean front-
    facing photo is used as the identity anchor (hero_bytes) for new shoots,
    feeding into the existing produce() / gemini_generate() path that already
    reliably handles one garment image + one identity reference image — the
    same mechanism used by all working recast/extend flows."""
    rec = _load(mid)
    if not rec: return None
    refs = rec.get("refs", [])
    grids = [r for r in refs if r.get("charsheet") == "grid"]
    if not grids: return None
    batch = grids[-1].get("batch")
    frames = [r for r in refs if r.get("charsheet") == "frame" and r.get("batch") == batch]
    front = next((r for r in frames if r.get("pose") == "front"), None)
    if not front:
        front = frames[0] if frames else None
    if not front: return None
    fp = _mpath(mid) / front["file"]
    return fp.read_bytes() if fp.exists() else None



def latest_charsheet_identity_frames(mid):
    """Returns a list of (pose_label, bytes) for the model's most recent
    character-sheet batch, picking front / back / close-up(front) specifically
    — full-body coverage from two angles plus a sharp facial-detail shot.
    Sending individual sliced frames (rather than the single grid collage) as
    separate, individually-numbered images is the approach confirmed by
    research into Gemini's documented multi-image identity-consistency
    patterns and how dedicated virtual-try-on platforms structurally separate
    identity input from garment input. Returns [] if the model has no
    character sheet, or if the specific frames aren't found (falls back to
    whatever frame refs exist in the latest batch, up to 3, if the named ones
    are missing for any reason)."""
    rec = _load(mid)
    if not rec: return []
    refs = rec.get("refs", [])
    grids = [r for r in refs if r.get("charsheet") == "grid"]
    if not grids: return []
    batch = grids[-1].get("batch")
    frames = [r for r in refs if r.get("charsheet") == "frame" and r.get("batch") == batch]
    if not frames: return []
    mdir = _mpath(mid)
    out = []
    by_pose = {r.get("pose"): r for r in frames}
    for label in CHARSHEET_IDENTITY_FRAMES:
        r = by_pose.get(label)
        if r:
            fp = mdir / r["file"]
            if fp.exists():
                out.append((label, fp.read_bytes()))
    if not out:
        # Named frames missing for some reason — fall back to the first 3 frames in this batch.
        for r in frames[:3]:
            fp = mdir / r["file"]
            if fp.exists():
                out.append((r.get("pose", "reference"), fp.read_bytes()))
    return out

def _public(rec):
    mid = rec["id"]; pf = _primary_file(rec)
    refs = rec.get("refs", [])
    return {
        "id": mid, "name": rec.get("name", ""), "created": rec.get("created", ""),
        "source": rec.get("source", "shoot"), "source_shoot": rec.get("source_shoot", ""),
        "tags": rec.get("tags", {}) or {},
        "thumb": f"/models/{mid}/{pf}" if pf else "",
        "ref_count": len(refs),
        "has_character_sheet": any(r.get("charsheet") == "grid" for r in refs),
        "kept_batch": rec.get("kept_batch", ""),
        "refs": [{"file": r["file"], "pose": r.get("pose", "image"),
                  "primary": bool(r.get("primary")),
                  "charsheet": r.get("charsheet", ""),
                  "batch": r.get("batch", ""),
                  "url": f"/models/{mid}/{r['file']}"} for r in refs],
    }


async def save_model(request: Request,
                     pid: str = Form(...),
                     files: str = Form(...),        # JSON list of filenames from the shoot
                     name: str = Form(""),
                     ethnicity: str = Form(""),
                     gender: str = Form(""),
                     vibe: str = Form("")):
    me = _me(request)
    import main
    if pid not in main.PRODUCTS:
        raise HTTPException(404, "Unknown shoot")
    if not main.owns(request, pid):
        raise HTTPException(403, "Not your shoot")
    ctx = main.PRODUCTS[pid]; opts = ctx.get("opts", {}) or {}
    try:
        sel = json.loads(files); assert isinstance(sel, list) and sel
    except Exception:
        raise HTTPException(400, "No images selected")
    hero_file = Path(ctx["hero_path"]).name if ctx.get("hero_path") else None
    poses = {m["file"]: m.get("pose", "image") for m in ctx.get("manifest", [])}
    final_name = name.strip() or f"Model {uuid.uuid4().hex[:8]}"
    if _name_taken(final_name, owner=me["id"]):
        raise HTTPException(409, f"You already have a model named \"{final_name}\". Please choose a different name.")
    mid = uuid.uuid4().hex[:8]
    mdir = _mpath(mid); mdir.mkdir(parents=True, exist_ok=True)
    refs = []
    for fn in sel:
        fn = Path(fn).name
        src = Path(ctx["pdir"]) / fn
        if not src.exists(): continue
        try: shutil.copy2(src, mdir / fn)
        except Exception: continue
        refs.append({"file": fn, "pose": poses.get(fn, "image"), "primary": (fn == hero_file)})
    if not refs:
        shutil.rmtree(mdir, ignore_errors=True)
        raise HTTPException(400, "None of the selected images were found")
    if not any(r["primary"] for r in refs):
        refs[0]["primary"] = True
    rec = {
        "id": mid, "name": final_name,
        "owner": me["id"], "owner_email": me["email"],
        "created": datetime.now().isoformat(timespec="seconds"),
        "source": "shoot", "source_pid": pid,
        "source_shoot": main.shoot_no_str(ctx.get("no", 0)),
        "tags": {"ethnicity": ethnicity or opts.get("style", ""),
                 "gender": gender or main.GENDER_BY_CAT.get(opts.get("category", ""), ""),
                 "vibe": vibe or ""},
        "refs": refs,
    }
    _save(mid, rec)
    return {"ok": True, "id": mid, "model": _public(rec)}


async def list_models(request: Request):
    u = _me(request)
    out = []
    for d in sorted(MODELS_DIR.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True):
        if not d.is_dir(): continue
        rec = _load(d.name)
        if rec and _can_see(u, rec): out.append(_public(rec))
    return {"models": out}


async def get_model(mid: str, request: Request):
    rec, _u = _owned(request, mid)
    return _public(rec)


async def get_model_shoots_used_in(mid: str, request: Request):
    """Every shoot whose opts.model_id matches this model — the tracking that
    Step 1b ('Add more reference shots' across any shoot the model's been used
    in) depends on. Scans main.PRODUCTS rather than maintaining a separate
    index, so it's always consistent with whatever's actually saved."""
    rec, _u = _owned(request, mid)
    import main
    out = []
    for pid, ctx in main.PRODUCTS.items():
        if (ctx.get("opts") or {}).get("model_id") == mid:
            out.append({
                "pid": pid,
                "name": ctx.get("name") or main.shoot_no_str(ctx.get("no", 0)),
                "created": ctx.get("created", ""),
                "image_count": len(ctx.get("manifest", [])),
            })
    out.sort(key=lambda x: x["created"], reverse=True)
    return {"shoots": out}


async def get_model_by_shoot(pid: str, request: Request):
    u = _me(request)
    rec = _find_by_pid(pid)
    return {"model": _public(rec) if (rec and _can_see(u, rec)) else None}


async def update_model(mid: str, request: Request,
                       name: str = Form(None), ethnicity: str = Form(None),
                       gender: str = Form(None), vibe: str = Form(None)):
    rec, _u = _owned(request, mid)
    if name is not None and name.strip():
        new_name = name.strip()
        if _name_taken(new_name, owner=rec.get("owner"), exclude_mid=mid):
            raise HTTPException(409, f"You already have a model named \"{new_name}\". Please choose a different name.")
        rec["name"] = new_name
    tags = rec.setdefault("tags", {})
    if ethnicity is not None: tags["ethnicity"] = ethnicity
    if gender is not None: tags["gender"] = gender
    if vibe is not None: tags["vibe"] = vibe
    _save(mid, rec)
    return {"ok": True, "model": _public(rec)}


async def delete_model(mid: str, request: Request):
    _owned(request, mid)
    shutil.rmtree(_mpath(mid), ignore_errors=True)
    return {"ok": True}


async def delete_ref(mid: str, filename: str, request: Request):
    rec, _u = _owned(request, mid)
    filename = Path(filename).name
    refs = rec.get("refs", [])
    target = next((r for r in refs if r["file"] == filename), None)
    if not target: raise HTTPException(404, "Reference not found")
    if target.get("primary"): raise HTTPException(400, "Cannot remove the primary reference image. Set another image as primary first.")
    new = [r for r in refs if r["file"] != filename]
    if not new: raise HTTPException(400, "A model must keep at least one reference image")
    if not any(r.get("primary") for r in new): new[0]["primary"] = True
    rec["refs"] = new
    _save(mid, rec)
    try: (_mpath(mid) / filename).unlink(missing_ok=True)
    except Exception: pass
    return {"ok": True, "model": _public(rec)}


MIN_CHARSHEET_REFS = 2
CHARSHEET_SLOT_LABELS = ["front", "back", "left side (knee-up)", "right side (knee-up)", "close-up (front)", "close-up (45°)"]

async def get_charsheet_prompt(mid: str, request: Request):
    """Returns a preview of the per-angle prompts that will be used, plus
    cost/balance info — does not generate."""
    rec, me = _owned(request, mid)
    import main
    refs = rec.get("refs", [])
    primary = next((r for r in refs if r.get("primary") and not r.get("charsheet")), None)
    if not primary:
        primary = next((r for r in refs if not r.get("charsheet")), None)
    if not primary:
        raise HTTPException(400, "Model has no original reference images to anchor the character sheet.")
    tags = rec.get("tags", {}) or {}
    gender = tags.get("gender", "female")
    ethnicity = tags.get("ethnicity", "")
    sample_prompt = main.build_charsheet_single_prompt(
        main.CHARSHEET_SINGLE_POSES[0][1], gender, ethnicity)
    cost_per_image = main.shoot_cost({"model_id": mid}, "1K")   # saved-model 1K rate
    total_cost = cost_per_image * 6
    return {
        "prompt": sample_prompt,
        "ref_count": len(refs),
        "cost": total_cost,
        "cost_per_image": cost_per_image,
        "num_images": 6,
        "balance": main.auth.get_balance(me["id"])
    }


async def generate_charsheet(mid: str, request: Request, prompt: str = Form(""), replace_batch: str = Form(None)):
    rec, me = _owned(request, mid)
    import main
    if main.PROVIDER != "gemini":
        raise HTTPException(400, "Character sheet generation requires a live Gemini API key.")

    refs = rec.get("refs", [])
    # Use the primary original reference (not a previous charsheet frame) as the identity anchor.
    original_refs = [r for r in refs if not r.get("charsheet")]
    primary = next((r for r in original_refs if r.get("primary")), None)
    if not primary:
        primary = original_refs[0] if original_refs else None
    if not primary:
        raise HTTPException(400, "Model has no original reference images to anchor the character sheet.")

    mdir = _mpath(mid)
    ref_fp = mdir / primary["file"]
    if not ref_fp.exists():
        raise HTTPException(400, "Primary reference image file is missing on disk.")
    primary_bytes = ref_fp.read_bytes()

    tags = rec.get("tags", {}) or {}
    gender = tags.get("gender", "female")
    ethnicity = tags.get("ethnicity", "")

    cost_per_image = main.shoot_cost({"model_id": mid}, "1K")   # saved-model 1K rate
    total_cost = cost_per_image * 6
    _bal = main.auth.get_balance(me["id"])
    if _bal < total_cost:
        raise HTTPException(402, f"Insufficient balance. Generating a character sheet costs {total_cost} credits ({6} × {cost_per_image}); your balance is {_bal}.")

    # Remove the previous batch first if the user chose to replace.
    if replace_batch:
        keep = []
        for r in refs:
            if r.get("charsheet") and r.get("batch") == replace_batch:
                try: (mdir / r["file"]).unlink(missing_ok=True)
                except Exception: pass
            else:
                keep.append(r)
        refs = keep
        rec["refs"] = refs
        if rec.get("kept_batch") == replace_batch:
            rec["kept_batch"] = ""

    stamp = uuid.uuid4().hex[:6]
    new_refs = []
    frame_bytes_list = []
    charged = 0

    for i, (slot_label, pose_desc, ar) in enumerate(main.CHARSHEET_SINGLE_POSES):
        single_prompt = main.build_charsheet_single_prompt(pose_desc, gender, ethnicity)
        try:
            # Each angle: primary reference as hero_bytes (identity anchor),
            # no garment image (garment slot = None since we're generating a
            # neutral-outfit reference, not dressing in a specific product).
            raw = main.produce(single_prompt, None, primary_bytes,
                               seed=None, ar=ar, allow_rev=False, pose=slot_label)
        except Exception as e:
            # Partial failure: if some images were generated successfully,
            # save what we have rather than rolling back entirely.
            main.log_event(type="charsheet", pid="-", seed="-", pose=slot_label,
                           category="-", model=mid, status="error", cost=0,
                           file=f"charsheet_{mid}", error=str(e), user=me["email"])
            if not frame_bytes_list:
                # Nothing generated at all — raise cleanly.
                raise HTTPException(502, f"Character sheet generation failed on angle '{slot_label}': {e}")
            # At least some images generated — break and save what we have.
            break

        fn = f"charsheet_{stamp}_{i}.jpg"
        (mdir / fn).write_bytes(raw)
        new_refs.append({"file": fn, "pose": slot_label, "primary": False, "charsheet": "frame", "batch": stamp})
        frame_bytes_list.append(raw)

        # Charge immediately after each successful generation (per-user wallet).
        main.auth.adjust_balance(me["id"], -cost_per_image)
        charged += cost_per_image
        main.log_event(type="charsheet", pid="-", seed="-", pose=slot_label,
                       category="-", model=mid, status="success", cost=cost_per_image,
                       file=fn, user=me["email"])

    if not frame_bytes_list:
        raise HTTPException(502, "Character sheet generation produced no images.")

    # Build the display grid from the real generated photos.
    try:
        grid_bytes = main.compose_display_grid(frame_bytes_list)
    except Exception as e:
        grid_bytes = None  # non-fatal — frames are already saved, grid is just display

    if grid_bytes:
        grid_fn = f"charsheet_grid_{stamp}.jpg"
        (mdir / grid_fn).write_bytes(grid_bytes)
        new_refs.insert(0, {"file": grid_fn, "pose": "character sheet (full grid)",
                             "primary": False, "charsheet": "grid", "batch": stamp})

    rec.setdefault("refs", []).extend(new_refs)
    _save(mid, rec)
    return {
        "ok": True,
        "model": _public(rec),
        "batch": stamp,
        "balance": main.auth.get_balance(me["id"]),
        "cost": charged,
        "frames_generated": len(frame_bytes_list)
    }


async def delete_charsheet_batch(mid: str, batch: str, request: Request):
    rec, _u = _owned(request, mid)
    mdir = _mpath(mid)
    refs = rec.get("refs", [])
    keep = []
    removed = 0
    for r in refs:
        if r.get("charsheet") and r.get("batch") == batch:
            try: (mdir / r["file"]).unlink(missing_ok=True)
            except Exception: pass
            removed += 1
        else:
            keep.append(r)
    if removed == 0:
        raise HTTPException(404, "Character sheet batch not found")
    rec["refs"] = keep
    # If the kept batch was the one just deleted, clear the kept flag.
    if rec.get("kept_batch") == batch:
        rec["kept_batch"] = ""
    _save(mid, rec)
    return {"ok": True, "model": _public(rec)}


async def keep_charsheet_batch(mid: str, batch: str, request: Request):
    """Persist which character-sheet batch the user has explicitly kept, so
    the 'Saved' state survives page refresh / modal re-open (previously this
    was JS-memory-only and reset on every load)."""
    rec, _u = _owned(request, mid)
    # Validate the batch actually exists on this model.
    if not any(r.get("charsheet") and r.get("batch") == batch for r in rec.get("refs", [])):
        raise HTTPException(404, "Character sheet batch not found")
    rec["kept_batch"] = batch
    _save(mid, rec)
    return {"ok": True, "model": _public(rec)}


def register(app):
    """Attach all saved-model routes to the main app (avoids include_router)."""
    app.add_api_route("/api/models/save", save_model, methods=["POST"])
    app.add_api_route("/api/models", list_models, methods=["GET"])
    app.add_api_route("/api/models/by-shoot/{pid}", get_model_by_shoot, methods=["GET"])
    app.add_api_route("/api/models/{mid}", get_model, methods=["GET"])
    app.add_api_route("/api/models/{mid}/shoots-used-in", get_model_shoots_used_in, methods=["GET"])
    app.add_api_route("/api/models/{mid}", update_model, methods=["PATCH"])
    app.add_api_route("/api/models/{mid}", delete_model, methods=["DELETE"])
    app.add_api_route("/api/models/{mid}/ref/{filename}", delete_ref, methods=["DELETE"])
    app.add_api_route("/api/models/{mid}/charsheet/prompt", get_charsheet_prompt, methods=["GET"])
    app.add_api_route("/api/models/{mid}/charsheet", generate_charsheet, methods=["POST"])
    app.add_api_route("/api/models/{mid}/charsheet/{batch}", delete_charsheet_batch, methods=["DELETE"])
    app.add_api_route("/api/models/{mid}/charsheet/{batch}/keep", keep_charsheet_batch, methods=["POST"])
