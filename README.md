# VDOfy Studio — on-model AI photography (ImageBuilder-style app)

Single app, run like the old ImageBuilder.

## Run it
1. (Windows) double-click **run_test.bat**  — or — `pip install -r requirements.txt` then `python main.py`
2. Browser opens at http://localhost:8080
3. Log in:
   - team password  -> `vdofy2024`  (can generate)
   - admin password -> `vdofyadmin` (also gets the Admin tab: load balance, set price)

## Demo vs Live
- **Leave `GEMINI_API_KEY` blank in `config.py`** -> runs in DEMO mode (placeholder images,
  no key needed) so you can click through the whole flow.
- **Paste your Gemini key in `config.py`** -> switches to LIVE Gemini 2.5 Flash Image.
  Nothing else changes.

## What it does
- Upload a garment -> pick model / scene / mood / aspect / framing / fidelity / number of poses
- Generates a **hero first**, then locks the seed + model + background so every other pose
  in the shoot matches (consistency engine)
- **Catalog fidelity** composites the real garment back over the generated image (PDP-grade)
- **Charge-on-success** wallet: images are only deducted when a generation succeeds
- **Admin panel**: load balance (in images) and set price-per-image for social vs catalog

## Where to put things
- Keys & all settings: **config.py**
- Backend logic: **main.py**
- UI: **templates/index.html**
- Outputs saved to: **data/outputs/**
- Wallet + pricing persisted in: **data/state.json**

## Going live notes
- For adult swimwear/lingerie, the Gemini call relaxes the sexual-content threshold only when
  you pass `allow_revealing`. This is **forced off for the kidswear category** in code — child
  safety filters are never relaxed.
- The catalog garment-preservation region is currently a heuristic box; for production swap in a
  clothing segmentation model (the compositing/feather stays the same).


<!-- new --># fashion_app
