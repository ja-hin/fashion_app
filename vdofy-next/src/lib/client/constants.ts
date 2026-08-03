'use client';

/** Option lists and labels shared across the studio UI. */

/** [display label, prompt text] — the prompt text is what reaches the model. */
export const POSES: Array<[string, string]> = [
  ['Straight standing', 'straight standing front'],
  ['One leg forward', 'one leg forward'],
  ['Contrapposto', 'contrapposto, weight on one leg'],
  ['Hands in pockets', 'hands in pockets'],
  ['One hand on hip', 'one hand on hip'],
  ['Both hands on waist', 'both hands on waist'],
  ['Arms crossed', 'arms crossed'],
  ['Over left shoulder', 'looking over the left shoulder'],
  ['Over right shoulder', 'looking over the right shoulder'],
  ['Walking toward camera', 'walking toward camera'],
  ['Walking away / back', 'walking away, back view'],
  ['Side pose — left', 'turned to her left, showing the left side'],
  ['Side pose — right', 'turned to her right, showing the right side'],
  ['¾ left', 'three-quarter turn to the left, face to camera'],
  ['¾ right', 'three-quarter turn to the right, face to camera'],
  ['Seated forward lean', 'seated, leaning forward'],
  ['Seated legs crossed', 'seated, legs crossed'],
  ['Seated one knee up', 'seated, one knee up'],
  ['Crouching', 'crouching pose'],
  ['Squat', 'squatting pose'],
  ['Hands touching hair', 'hands touching hair'],
  ['Hand near face / chin', 'hand near face, fingers near chin'],
  ['Jacket / shoulder drape', 'holding a jacket draped over one shoulder'],
  ['Adjusting collar', 'adjusting the collar and lapel'],
  ['Fabric movement', 'fabric in motion, flowing garment'],
  ['Dynamic turn / spin', 'dynamic turn or spin'],
];

export const CATEGORIES: Array<[string, string]> = [
  ['womenswear', 'Womenswear'],
  ['menswear', 'Menswear'],
  ['kidswear', 'Kidswear'],
  ['footwear', 'Footwear'],
  ['accessory', 'Accessory'],
];

export const INPUT_FAMILIES: Array<[string, string]> = [
  ['garment_in', 'Try on a Model'],
  ['extend', 'Extend (same model)'],
  ['recast', 'Swap Model'],
];

export const ETHNICITIES: Array<[string, string]> = [
  ['european', 'European / Western'],
  ['indian', 'Indian'],
  ['east_asian', 'East Asian'],
  ['southeast_asian', 'Southeast Asian'],
  ['middle_eastern', 'Middle Eastern'],
  ['african', 'Black / African'],
  ['latina', 'Latina / Hispanic'],
  ['diverse', 'Diverse (auto)'],
];

export const FRAMINGS: Array<[string, string]> = [
  ['full_body', 'Full body'],
  ['three_quarter', '¾'],
  ['knee_up', 'Knee-up'],
  ['waist_up', 'Waist-up'],
  ['portrait', 'Portrait'],
  ['close_up', 'Close-up'],
];

export const ASPECTS = ['4:5', '1:1', '9:16', '3:4', '16:9'];

export const RESOLUTIONS: Array<[string, string]> = [
  ['1K', '1K · standard'],
  ['2K', '2K · high'],
  ['4K', '4K · ultra'],
];

export const BACKDROPS = [
  'studio seamless',
  'lifestyle interior',
  'outdoor street',
  'editorial set',
];

export const MOODS = ['clean', 'warm editorial', 'moody', 'bright airy'];

export const LIGHTINGS = [
  'soft bright commercial',
  'golden hour',
  'high-key studio',
  'dramatic',
];

/** Mirrors the server-side GENDER_BY_CAT — used to pre-filter the model picker. */
export const GENDER_BY_CAT: Record<string, string> = {
  womenswear: 'female',
  menswear: 'male',
  kidswear: 'child',
  footwear: 'female',
  accessory: 'female',
};

export const VIEW_SLUGS = [
  'generate',
  'gallery',
  'models',
  'logs',
  'usage',
  'recharge',
  'admin',
] as const;

export type ViewSlug = (typeof VIEW_SLUGS)[number];

/** Views only an admin may open. */
export const ADMIN_VIEWS: ViewSlug[] = ['logs', 'admin'];