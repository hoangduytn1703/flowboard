// Character builder presets — shared between the GenerationDialog
// (uses `tokens` to bake into the prompt) and the ResultViewer detail
// panel (uses `label` to render country/vibe pills under the model
// badge). Keep `key` stable: it's persisted into `node.data.charCountry`
// / `node.data.charVibe` so the viewer can map back to a friendly label
// across reloads.
//
// Labels are Vietnamese for the picker UI; `tag` is the English noun
// injected into the dispatched prompt text.

export const CHARACTER_GENDERS = [
  { key: "male", label: "Nam", tag: "male" },
  { key: "female", label: "Nữ", tag: "female" },
  // Child models for children's clothes / toys (6/12). Flow makes clips of an ordinary dressed child; the
  // scene rules (agent `clip_style.CHILD_RULES`) keep hands off the child and the clothes.
  { key: "girl", label: "Bé gái", tag: "girl" },
  { key: "boy", label: "Bé trai", tag: "boy" },
] as const;

/** A child model (Bé gái / Bé trai): no makeup looks, no "wrong gender" hints. */
export function isChildModel(gender: string | null | undefined): boolean {
  return gender === "girl" || gender === "boy";
}

export const CHARACTER_COUNTRIES = [
  { key: "vn", label: "Việt Nam", tag: "Vietnamese" },
  { key: "jp", label: "Nhật Bản", tag: "Japanese" },
  { key: "kr", label: "Hàn Quốc", tag: "Korean" },
  { key: "cn", label: "Trung Quốc", tag: "Chinese" },
  { key: "th", label: "Thái Lan", tag: "Thai" },
  { key: "us", label: "Mỹ", tag: "American" },
  { key: "fr", label: "Pháp", tag: "French" },
] as const;

// Vibe presets drive everything *except* framing: makeup/grooming, hair,
// outfit, expression, lighting, backdrop, mood. Framing anchors (frontal
// face, both eyes, no occlusion, head-and-shoulders) are appended by the
// dialog so the character reference remains usable across downstream shots.
export const CHARACTER_VIBES = [
  {
    key: "clean",
    label: "Clean Girl",
    tokens: [
      "Clean Girl makeup styling, fresh dewy skin with sheer skin-tint coverage, healthy natural radiance, peachy cream blush on the cheek apples",
      "brushed-up laminated brows with clear brow gel finish, minimal eye makeup, glossy plump lips with lip-oil sheen",
      "slicked-back low bun or polished sleek hair, simple modern minimalist outfit, delicate gold hoop earrings",
      "relaxed friendly expression with a gentle subtle smile, soft natural gaze, soft natural daylight, airy bright tone, clean minimalist backdrop",
    ],
    // Men get their own grooming: the vibe's makeup / earrings put "Clean Girl" lip oil on a male model (7/11).
    male: [
      "clean, well-groomed men's look, clean-shaven or light stubble, healthy natural skin with real texture",
      "neat short hair, simple plain crew-neck t-shirt, no jewelry",
      "relaxed friendly expression with a gentle subtle smile, soft natural daylight, plain light wall behind",
    ],
  },
  {
    key: "douyin",
    label: "Douyin",
    tokens: [
      "Douyin-trend makeup styling, smooth luminous complexion with subtle pearl glow and natural skin texture",
      "shimmery glittery eyeshadow with light-catching pearl highlights, defined aegyo sal under-eye accent, individual cluster false lashes",
      "blurred-edge gradient lip in soft berry or muted red tone with diffused outline, delicate styled hair with face-framing strands, refined feminine outfit",
      "soft confident expression with a calm gaze, soft beauty lighting, clean pale studio backdrop, gentle dreamy atmosphere",
    ],
    // Men get their own grooming: the vibe's makeup / earrings put "Clean Girl" lip oil on a male model (7/11).
    male: [
      "trendy Douyin-style men's grooming, soft textured fringe hairstyle, natural skin with real texture",
      "fashionable everyday streetwear, a thin silver chain at most",
      "calm confident expression, soft natural window light, plain pale wall behind",
    ],
  },
  {
    key: "oldmoney",
    label: "Old Money",
    tokens: [
      "Old Money makeup styling, polished neutral palette in earth tones (taupe, nude, soft coral), matte refined skin finish",
      "softly contoured eyes with warm matte brown shadow, groomed defined brows, classic red or elegant nude-pink lip",
      "polished sleek hair, timeless tailored outfit, understated gold or pearl jewelry",
      "composed dignified expression with a calm refined gaze, soft directional studio lighting, warm neutral backdrop, timeless heritage atmosphere",
    ],
    // Men get their own grooming: the vibe's makeup / earrings put "Clean Girl" lip oil on a male model (7/11).
    male: [
      "Old Money men's grooming, neatly combed side-parted hair, clean-shaven, natural matte skin",
      "a crisp collared shirt or a fine knit polo, a simple watch",
      "composed calm expression, warm natural window light, warm neutral wall behind",
    ],
  },
  {
    key: "coldgirl",
    label: "Cold Girl",
    tokens: [
      "Cool-tone makeup styling, ash-pink, mauve and cool grey-brown palette, matte velvety skin finish",
      "cool-toned smoky eye, ash-pink blush, soft mauve lip, subtle high-point highlight on cheekbones, brow bone and cupid's bow",
      "sleek modern hair, edgy contemporary outfit, minimalist silver accessories",
      "cool composed expression with a confident detached gaze, cool-toned cinematic lighting, muted soft blue-grey backdrop, modern moody atmosphere",
    ],
    // Men get their own grooming: the vibe's makeup / earrings put "Clean Girl" lip oil on a male model (7/11).
    male: [
      "cool minimalist men's look, sleek modern haircut, natural skin with real texture",
      "dark simple modern outfit, minimal silver accessories",
      "cool composed expression, cool daylight, muted blue-grey wall behind",
    ],
  },
  {
    key: "kpop",
    label: "K-Pop",
    tokens: [
      "Seoul street-style makeup, glossy plump lips, soft sculpted contour, glittery inner-corner highlight, dewy skin",
      "glossy hair with face-framing layers, trendy stylish outfit, delicate accessories",
      "soft confident expression, gentle closed-lip smile",
      "soft beauty lighting, clean studio glow, smooth pastel backdrop",
    ],
    // Men get their own grooming: the vibe's makeup / earrings put "Clean Girl" lip oil on a male model (7/11).
    male: [
      "Seoul street-style men's look, soft layered hair, natural skin with real texture",
      "trendy casual outfit, minimal accessories",
      "soft confident closed-mouth smile, natural daylight, plain pastel wall behind",
    ],
  },
  {
    key: "casual",
    label: "Casual",
    tokens: [
      "minimal natural styling, fresh clear skin, soft tinted lips",
      "relaxed natural hair, simple everyday outfit",
      "warm friendly soft smile, gentle natural gaze",
      "soft natural daylight, plain light wall behind",
    ],
    // Men get their own grooming: the vibe's makeup / earrings put "Clean Girl" lip oil on a male model (7/11).
    male: [
      "everyday natural men's look, short natural hair, a little stubble, natural skin with real texture",
      "simple everyday t-shirt",
      "warm friendly soft smile, gentle natural gaze, soft natural daylight, plain light wall behind",
    ],
  },
] as const;

export type GenderKey = (typeof CHARACTER_GENDERS)[number]["key"];
export type CountryKey = (typeof CHARACTER_COUNTRIES)[number]["key"];
export type VibeKey = (typeof CHARACTER_VIBES)[number]["key"];

export function countryLabel(key: string | undefined): string | null {
  if (!key) return null;
  return CHARACTER_COUNTRIES.find((c) => c.key === key)?.label ?? null;
}

export function vibeLabel(key: string | undefined): string | null {
  if (!key) return null;
  return CHARACTER_VIBES.find((v) => v.key === key)?.label ?? null;
}
