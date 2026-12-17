import { LENGTHS, type CutHow, type CutPrompt } from "../../api/cut";
import { PromptBox } from "./PromptBox";

/** How the AI picks the parts of a video: on its own, by the seller's request, or spread evenly. */
export interface AiPick {
  how: Exclude<CutHow, "manual">;
  prompt: string;
  promptId: string;
  titleLang: string;
  lenKey: string;
  /** "Tuỳ chỉnh": minutes typed by the seller (kept as text while typing) */
  customMin: string;
  maxParts: number;
}

export const FORM_KEY = "flowboard.cut.form";
export const CUSTOM = "custom";
export const MAX_PARTS_CHOICES = [0, 3, 5, 8, 10, 15, 20, 30];
export const SUGGEST_HOWS: { key: AiPick["how"]; icon: string; label: string }[] = [
  { key: "ai", icon: "✨", label: "AI tự chọn đoạn hay" },
  { key: "prompt", icon: "✍️", label: "Theo yêu cầu của bạn" },
  { key: "even", icon: "⇔", label: "Chia đều theo độ dài" },
];
export const cleanMin = (v: unknown) => { const n = Number(v); return Number.isFinite(n) && n > 0 ? Math.min(20, Math.max(0.5, Math.round(n * 10) / 10)) : 2; };
const minLabel = (m: number) => `${String(m).replace(".", ",")} phút`;

/** The choice used last time (this browser), the prompt text filled from the saved prompts when they are known. */
export function loadAiPick(prompts: CutPrompt[] = []): AiPick {
  let raw: Record<string, unknown> = {};
  try { raw = JSON.parse(window.localStorage.getItem(FORM_KEY) || "{}") as Record<string, unknown>; } catch { /* private window */ }
  const promptId = typeof raw.promptId === "string" ? raw.promptId : "";
  const saved = prompts.find((p) => p.id === promptId) ?? (prompts.length === 1 ? prompts[0] : undefined);
  return {
    how: raw.how === "prompt" || raw.how === "even" ? raw.how : "ai",
    prompt: saved?.text ?? "",
    promptId: saved?.id ?? promptId,
    titleLang: typeof raw.titleLang === "string" ? raw.titleLang.slice(0, 30) : "",
    lenKey: raw.lenKey === CUSTOM || LENGTHS.some((l) => l.key === raw.lenKey) ? String(raw.lenKey) : "30-60",
    customMin: String(cleanMin(raw.customMin)),
    maxParts: MAX_PARTS_CHOICES.includes(Number(raw.maxParts)) ? Number(raw.maxParts) : 0,
  };
}

export function saveAiPick(p: AiPick) {
  try {
    window.localStorage.setItem(FORM_KEY, JSON.stringify({ how: p.how, lenKey: p.lenKey, maxParts: p.maxParts, promptId: p.promptId,
                                                           titleLang: p.titleLang, customMin: cleanMin(p.customMin) }));
  } catch { /* private window */ }
}

/** The body the agent takes (start / suggest). */
export function aiRequest(p: AiPick) {
  const custom = p.lenKey === CUSTOM;
  const len = custom ? { min: cleanMin(p.customMin) * 60, max: cleanMin(p.customMin) * 60 } : LENGTHS.find((l) => l.key === p.lenKey) ?? LENGTHS[1];
  return { how: p.how, prompt: p.how === "prompt" ? p.prompt : "", min_s: len.min, max_s: len.max,
           max_parts: p.how === "prompt" || custom ? 0 : p.maxParts, title_lang: p.how === "even" ? "" : p.titleLang };
}

/** "AI tự chọn · 30–60 giây" — the choice in a few words (a folded panel's summary). */
export function aiLabel(p: AiPick, prompts: CutPrompt[]): string {
  if (p.how === "prompt") {
    const name = prompts.find((x) => x.id === p.promptId && x.text.trim() === p.prompt.trim())?.name;
    return name ? `theo yêu cầu “${name}”` : p.prompt.trim() ? "theo yêu cầu bạn gõ" : "theo yêu cầu (chưa gõ)";
  }
  const len = p.lenKey === CUSTOM ? `mỗi đoạn ${minLabel(cleanMin(p.customMin))}` : LENGTHS.find((l) => l.key === p.lenKey)?.label ?? "";
  return [p.how === "even" ? "chia đều" : "AI tự chọn", len, p.maxParts && p.lenKey !== CUSTOM ? `tối đa ${p.maxParts} đoạn` : ""].filter(Boolean).join(" · ");
}

/**
 * The fields of the AI's choice: how (its own pick / the seller's request / evenly), the request (saved prompts), how
 * long each part and how many. Used before analysing (the form) and on a card ("✨ Gợi ý lại").
 */
export function AiPickFields({ value, onChange, prompts, onPrompts, langs, promptMax, duration, compact }: {
  value: AiPick;
  onChange: (next: AiPick) => void;
  prompts: CutPrompt[];
  onPrompts: (list: CutPrompt[]) => void;
  langs: string[];
  promptMax: number;
  /** the video's length (s), to say how many parts "Tuỳ chỉnh" gives; 0 = not known */
  duration?: number;
  compact?: boolean;
}) {
  const set = (patch: Partial<AiPick>) => onChange({ ...value, ...patch });
  const custom = value.lenKey === CUSTOM;
  return (
    <div className="ct-ai">
      <select className="qt-input" value={value.how} onChange={(e) => set({ how: e.target.value as AiPick["how"] })} aria-label="AI chọn đoạn theo cách nào">
        {SUGGEST_HOWS.map((h) => <option key={h.key} value={h.key}>{h.icon} {h.label}</option>)}
      </select>
      {value.how === "prompt" ? (
        <PromptBox compact={compact} prompts={prompts} onPrompts={onPrompts} pickedId={value.promptId} onPick={(promptId) => set({ promptId })}
                   text={value.prompt} onText={(prompt) => set({ prompt })} lang={value.titleLang} onLang={(titleLang) => set({ titleLang })}
                   langs={langs} maxLength={promptMax} />
      ) : (
        <div className="ct-ai__opts">
          <select className="qt-input" value={value.lenKey} onChange={(e) => set({ lenKey: e.target.value })} aria-label="Mỗi đoạn dài">
            {LENGTHS.map((l) => <option key={l.key} value={l.key}>{l.label}</option>)}
            <option value={CUSTOM}>Tuỳ chỉnh — tự nhập số phút…</option>
          </select>
          {custom ? (
            <label className="ct-ai__custom" title="Mỗi đoạn dài đúng số phút này; đoạn cuối lấy hết phần còn lại của video">
              <input className="qt-input" type="number" min={0.5} max={20} step={0.5} inputMode="decimal" value={value.customMin} aria-label="Số phút mỗi đoạn"
                     onChange={(e) => set({ customMin: e.target.value })} onBlur={() => set({ customMin: String(cleanMin(value.customMin)) })} />
              <span>phút / đoạn{duration ? ` → ${Math.max(1, Math.ceil((duration - 3) / (cleanMin(value.customMin) * 60)))} đoạn` : ""}</span>
            </label>
          ) : (
            <select className="qt-input" value={value.maxParts} onChange={(e) => set({ maxParts: Number(e.target.value) })} aria-label="Số đoạn tối đa">
              {MAX_PARTS_CHOICES.map((n) => <option key={n} value={n}>{n ? `tối đa ${n} đoạn` : "số đoạn: tự động"}</option>)}
            </select>
          )}
        </div>
      )}
    </div>
  );
}
