/**
 * The parts of one video as text — the "✍️ Văn bản" tab of the parts editor, kept in sync with the table:
 *
 *     1. [00:00–01:13]: Tiêu đề đoạn 1 - Tiêu đề phụ
 *     2. [01:15–02:29]: Tiêu đề đoạn 2
 *
 * Every non-empty line must be in that shape (the number in front may be left out, `**` / backticks around it are
 * ignored, the dash between the times may be -, –, — or ~). Times are m:ss or h:mm:ss, a decimal part allowed
 * (01:13.5). The second title is optional: after the last " - " of the line. Nothing is cut until every line reads.
 */

export interface ListPart { start: number; end: number; title: string; subtitle: string }
export interface ListProblem { line: number; message: string }
export interface ListCheck { parts: ListPart[]; problems: ListProblem[]; empty: boolean }

export const LIST_SAMPLE = "1. [00:00–01:13]: Tiêu đề đoạn 1 - Tiêu đề phụ\n2. [01:15–02:29]: Tiêu đề đoạn 2\n3. [02:29–03:41]: Tiêu đề đoạn 3";
export const LIST_SHAPE = "1. [00:00–01:13]: Tiêu đề - Tiêu đề phụ";

/** Same limits as the agent (``dub_split.CUT_MIN`` / ``MAX_PARTS`` / ``SUBTITLE_MAX``, ``video_cut.MAX_DURATION_S``). */
export const PART_MIN_S = 3;
export const MAX_LIST_PARTS = 30;
const MAX_VIDEO_S = 60 * 60;
const TITLE_MAX = 80;
const SUBTITLE_MAX = 120;

const TIME = String.raw`\d{1,3}:\d{1,2}(?::\d{1,2})?(?:[.,]\d{1,3})?`;
const LINE = new RegExp(String.raw`^(?:(\d{1,3})\s*[.)]\s*)?\[\s*(${TIME})\s*[-–—~]\s*(${TIME})\s*\]\s*[:：]?\s*(.*)$`);
/** " - " between the title and the second title (the last one on the line, so a title may hold a dash itself) */
const SUB_SPLIT = /\s+[-–—]\s+(?!.*\s[-–—]\s)/;

/** Seconds of "m:ss" / "h:mm:ss" (null when a minute / second field is 60 or more). */
export function timeOf(text: string): number | null {
  const [clock, frac = ""] = text.replace(",", ".").split(".");
  const bits = clock.split(":").map(Number);
  if (bits.some((n) => !Number.isFinite(n))) return null;
  const [h, m, s] = bits.length === 3 ? bits : [0, bits[0], bits[1]];
  if (s >= 60 || (bits.length === 3 && m >= 60)) return null;
  return h * 3600 + m * 60 + s + (frac ? Number(`0.${frac}`) : 0);
}

/** "01:13", "1:02:03", "01:13.5" — how a time is written in the list. */
export function listClock(sec: number): string {
  const v = Math.max(0, Math.round(sec * 10) / 10);
  const h = Math.floor(v / 3600);
  const m = Math.floor((v - h * 3600) / 60);
  const s = v - h * 3600 - m * 60;
  const ss = Number.isInteger(s) ? String(s).padStart(2, "0") : s.toFixed(1).padStart(4, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${String(m).padStart(2, "0")}:${ss}`;
}

/** One line of the list for a part (the times "--:--" when not known yet — the line then asks to be filled in). */
export function listLine(n: number, start: number | null, end: number | null, title: string, subtitle: string): string {
  const t = (v: number | null) => (v === null ? "--:--" : listClock(v));
  const sub = subtitle.trim();
  return `${n}. [${t(start)}–${t(end)}]: ${title.trim()}${sub ? ` - ${sub}` : ""}`;
}

/** Every line read and checked; ``duration`` (seconds, 0 = not known yet) also checks the times fit in the video. */
export function checkList(text: string, duration = 0): ListCheck {
  const parts: ListPart[] = [];
  const problems: ListProblem[] = [];
  const long = duration > 0 ? ` (video dài ${listClock(duration)})` : "";
  text.split(/\r?\n/).forEach((raw, k) => {
    const line = raw.replace(/\*\*|__|`/g, "").trim();
    if (!line) return;
    const n = k + 1;
    const m = LINE.exec(line);
    if (!m) {
      problems.push({ line: n, message: `sai định dạng — cần đúng kiểu  ${LIST_SHAPE}` });
      return;
    }
    const [, , a, b, rest] = m;
    const start = timeOf(a);
    const end = timeOf(b);
    const words = rest.replace(/\s+/g, " ").trim();
    const cut = SUB_SPLIT.exec(words);
    const title = (cut ? words.slice(0, cut.index) : words).trim();
    const subtitle = cut ? words.slice(cut.index + cut[0].length).trim() : "";
    if (start === null || end === null) {
      problems.push({ line: n, message: `giờ “${start === null ? a : b}” không hợp lệ (phút, giây phải nhỏ hơn 60)` });
    } else if (end <= start) {
      problems.push({ line: n, message: "giờ kết thúc phải sau giờ bắt đầu" });
    } else if (end - start < PART_MIN_S) {
      problems.push({ line: n, message: `đoạn ngắn hơn ${PART_MIN_S} giây` });
    } else if (start >= MAX_VIDEO_S) {
      problems.push({ line: n, message: "bắt đầu quá 60 phút (video dài tối đa 60 phút)" });
    } else if (duration > 0 && start >= duration - 0.05) {
      problems.push({ line: n, message: `bắt đầu sau cuối video${long}` });
    } else if (duration > 0 && end > duration + 0.05) {
      problems.push({ line: n, message: `kết thúc sau cuối video${long}` });
    } else if (!title) {
      problems.push({ line: n, message: "thiếu tiêu đề sau dấu “:”" });
    } else if (title.length > TITLE_MAX) {
      problems.push({ line: n, message: `tiêu đề dài ${title.length} ký tự — tối đa ${TITLE_MAX}` });
    } else if (subtitle.length > SUBTITLE_MAX) {
      problems.push({ line: n, message: `tiêu đề phụ dài ${subtitle.length} ký tự — tối đa ${SUBTITLE_MAX}` });
    } else {
      parts.push({ start: Math.round(start * 100) / 100, end: Math.round(end * 100) / 100, title, subtitle });
    }
  });
  const empty = !parts.length && !problems.length;
  if (parts.length + problems.length > MAX_LIST_PARTS) {
    problems.push({ line: 0, message: `tối đa ${MAX_LIST_PARTS} đoạn một video` });
  }
  return { parts, problems, empty };
}
