/**
 * Central config — every setting is read from the environment, with a safe
 * fallback for local dev. Port of the old config.py.
 *
 * Server-only: this module reads process.env and must never be imported from a
 * client component.
 */
import 'server-only';

function env(name: string, fallback: string): string {
  const v = process.env[name];
  return v === undefined || v === '' ? fallback : v;
}

function envInt(name: string, fallback: number): number {
  const n = Number.parseInt(env(name, String(fallback)), 10);
  return Number.isFinite(n) ? n : fallback;
}

// ── Database ────────────────────────────────────────────────────────
export const MONGODB_URI = env('MONGODB_URI', 'mongodb://127.0.0.1:27017');
export const MONGODB_DB = env('MONGODB_DB', 'aimagegen');

// ── Keys ────────────────────────────────────────────────────────────
export const GEMINI_API_KEY = env('GEMINI_API_KEY', '').trim();

/** "gemini" when a live key is present, otherwise "mock" (DEMO mode). */
export const PROVIDER: 'gemini' | 'mock' = GEMINI_API_KEY ? 'gemini' : 'mock';

// ── Image engines ───────────────────────────────────────────────────
// BASE = everything (poses, edits, imagined-model heroes).
// HERO = the saved-model hero only — the one call where identity is decided.
export const BASE_MODEL_ID = env('BASE_MODEL_ID', 'gemini-3.1-flash-lite-image');
export const HERO_MODEL_ID = env('HERO_MODEL_ID', 'gemini-3.1-flash-image');

// ── Admin account (seeded on first boot if no admin exists) ─────────
export const ADMIN_EMAIL = env('ADMIN_EMAIL', 'admin@vdofy.app');
export const ADMIN_PASSWORD = env('ADMIN_PASSWORD', 'vdofyadmin');

// ── Wallet & limits ─────────────────────────────────────────────────
export const DEFAULT_BALANCE_IMAGES = envInt('DEFAULT_BALANCE_IMAGES', 100);
export const PRICE_PER_IMAGE = 1; // legacy flat fallback; real pricing is the admin grid
export const MAX_IMG_PX = 1400;

// ── Storage ─────────────────────────────────────────────────────────
export const STORAGE_DRIVER = env('STORAGE_DRIVER', 'local');
export const DATA_DIR = env('DATA_DIR', './data');

// ── Prompt Genie (legacy knobs kept so migrated state stays meaningful) ──
export const GENIE_FREE_PER_PROMPT = 1;
export const GENIE_PRICE_PER_IMPROVE = 0.1;
export const GENIE_MAX_PER_PROMPT = 5;

// ── What a call costs US, in USD per 1,000,000 tokens ───────────────
// Purely for the "Cost (USD)" column in the Logs tab — this is our own spend
// with Google, NOT what the user is charged (that stays the credits grid).
export type TokenRate = { in: number; out: number };

export const TOKEN_RATE_DEFAULT: TokenRate = { in: 0.3, out: 30.0 };

export const TOKEN_RATES_USD: Record<string, TokenRate> = (() => {
  const base: Record<string, TokenRate> = {
    'gemini-3.1-flash-image': { in: 0.3, out: 30.0 },
    'gemini-3.1-flash-lite-image': { in: 0.1, out: 20.0 },
    'gemini-2.5-flash': { in: 0.3, out: 2.5 },
  };
  const raw = env('TOKEN_RATES_USD', '');
  if (!raw) return base;
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object') Object.assign(base, parsed);
  } catch {
    // Bad JSON must never stop the app booting — keep the defaults.
  }
  return base;
})();

export const VERSION = '1.0.0';