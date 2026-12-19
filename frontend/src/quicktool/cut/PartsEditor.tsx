import { useEffect, useMemo, useRef, useState } from "react";
import { rewriteCutList } from "../../api/cut";
import { toast } from "../../store/toast";
import { clockText } from "./MinSec";
import { checkList, LIST_SAMPLE, LIST_SHAPE, listLine } from "./cutList";
import { checkPlan, newRow, PartsTable, type PlanRow } from "./PartsTable";

type View = "table" | "text";
export type TextState = "" | "empty" | "bad";
const VIEW_KEY = "flowboard.cut.partsView";
const SHOW_PROBLEMS = 6;
const PLACEHOLDER = `${LIST_SAMPLE}\n\nHoặc gõ tự do, VD: đoạn 1 từ 0:30 tới 1:45 tên Mở hộp, đoạn 2 từ 2 phút tới hết tên Chốt đơn — rồi bấm ✨ AI viết lại.`;
const errMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));

function savedView(): View | null {
  try {
    const v = window.localStorage.getItem(VIEW_KEY);
    return v === "table" || v === "text" ? v : null;
  } catch {
    return null;
  }
}

/** The rows as list lines — times the tool works out (an empty end = up to the next part…) written in full. */
export function rowsText(rows: PlanRow[], duration: number): string {
  const checked = checkPlan(rows, duration);
  // the blank row a new table starts with is not a part yet
  const blank = (r: PlanRow) => !r.title.trim() && !r.subtitle.trim() && r.end === null && !r.start;
  return rows
    .flatMap((r, i) => (blank(r) ? [] : [{ r, c: checked[i] }]))
    .map(({ r, c }, n) => listLine(n + 1, c.start, c.end, r.title, r.subtitle))
    .join("\n");
}

/**
 * The parts of one video, two ways to fill them in — the same parts: "▦ Bảng" (the table: minutes + seconds boxes, ⏱,
 * ▶) and "✍️ Văn bản" (one line per part, `1. [00:00–01:13]: Tiêu đề - Tiêu đề phụ`, pasted or typed). A text that
 * reads fills the table as it is typed; opening the text tab writes the table out. While the text has a line that does
 * not read (or the text is empty), ``onTextState("bad" | "empty")``: nothing may be cut. Words typed any other way
 * ("đoạn 1 từ 0:30 tới 1:45 tên…") are rewritten into the list by "✨ AI viết lại" — the AI only converts: the times and
 * titles stay the seller's, and what it had to work out itself is listed to be checked.
 */
export function PartsEditor({ rows, onRows, duration, disabled, showAll, now, onPlay, defaultView, onTextState }: {
  rows: PlanRow[];
  onRows: (rows: PlanRow[]) => void;
  /** the video's length, seconds (0 = not known yet — still downloading) */
  duration: number;
  disabled?: boolean;
  showAll: boolean;
  now?: () => number | null;
  onPlay?: (start: number, end: number) => void;
  /** the tab to open on when the seller never picked one */
  defaultView: View;
  /** the text tab: "" fine (or the table is open) · "empty" nothing typed · "bad" a line does not read */
  onTextState: (state: TextState) => void;
}) {
  const [view, setViewState] = useState<View>(() => savedView() ?? defaultView);
  const [text, setText] = useState(() => (view === "text" ? rowsText(rows, duration) : ""));
  // "✨ AI viết lại": the words as typed before it (to go back to) and what it says to check
  const [aiBusy, setAiBusy] = useState(false);
  const [aiNotes, setAiNotes] = useState<string[]>([]);
  const [typed, setTyped] = useState<string | null>(null);
  // the rows the text tab last put in the table: rows arriving that are not these (the AI filled the table, a poll)
  // rewrite the text
  const fromText = useRef<PlanRow[] | null>(rows);
  const check = useMemo(() => checkList(text, duration), [text, duration]);
  const textBad = view === "text" && (check.empty || check.problems.length > 0);

  const textState: TextState = !textBad ? "" : check.empty ? "empty" : "bad";
  useEffect(() => { onTextState(textState); }, [textState]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (view === "text" && rows !== fromText.current) {
      fromText.current = rows;
      setText(rowsText(rows, duration));
      setAiNotes([]);  // other parts now (the AI picked them, a poll): the rewrite's notes are about the old ones
      setTyped(null);
    }
  }, [rows]); // eslint-disable-line react-hooks/exhaustive-deps

  function setView(next: View) {
    if (next === view) return;
    if (next === "text") {
      fromText.current = rows;
      setText(rowsText(rows, duration));
    } else if (textBad && !check.empty) {
      toast.warning(`Văn bản còn ${check.problems.length} dòng sai — bảng giữ các đoạn đúng gần nhất.`);
    }
    setViewState(next);
    try { window.localStorage.setItem(VIEW_KEY, next); } catch { /* private window */ }
  }
  function changeText(value: string) {
    setText(value);
    const c = checkList(value, duration);
    if (c.empty || c.problems.length) return;  // the table keeps the last parts that read
    const next: PlanRow[] = c.parts.map((p, i) => ({ ...(rows[i] ?? newRow()), start: p.start, end: p.end, title: p.title, subtitle: p.subtitle }));
    fromText.current = next;
    onRows(next);
  }

  async function rewrite() {
    const before = text;
    setAiBusy(true);
    try {
      const r = await rewriteCutList(before, duration);
      if (!r.parts.length) {
        setAiNotes(r.notes);
        toast.warning(r.notes[0] ?? "AI không thấy đoạn nào có giờ — ghi rõ từ giờ nào tới giờ nào.");
        return;
      }
      changeText(r.parts.map((p, i) => listLine(i + 1, p.start, p.end, p.title, p.subtitle)).join("\n"));
      setTyped(before);
      setAiNotes(r.notes);
      toast.success(`AI viết lại ${r.parts.length} đoạn${r.notes.length ? " — xem các dòng cần kiểm" : ""}, rồi bấm Cắt.`);
    } catch (e) {
      toast.error(errMessage(e));
    } finally {
      setAiBusy(false);
    }
  }
  function backToTyped() {
    if (typed === null) return;
    changeText(typed);
    setTyped(null);
    setAiNotes([]);
  }

  const total = check.parts.reduce((n, p) => n + p.end - p.start, 0);
  // words typed freely (no line in the list's shape): the AI box says it — no wall of "sai định dạng" under it
  const allFree = !check.parts.length && check.problems.length > 0 && check.problems.every((p) => p.message.startsWith("sai định dạng"));
  return (
    <div className="ct-pe">
      <div className="ct-pe__tabs" role="tablist" aria-label="Cách nhập các đoạn">
        <button type="button" role="tab" aria-selected={view === "table"} className={`ct-pe__tab${view === "table" ? " is-on" : ""}`}
                onClick={() => setView("table")}>▦ Bảng</button>
        <button type="button" role="tab" aria-selected={view === "text"} className={`ct-pe__tab${view === "text" ? " is-on" : ""}`}
                onClick={() => setView("text")}>✍️ Văn bản{textBad && !check.empty ? <span className="ct-pe__dot" aria-label="có dòng sai" /> : null}</button>
        <small className="ct-pe__sync" title="Sửa ở Bảng thì Văn bản đổi theo, và ngược lại">⇄ cùng một danh sách</small>
      </div>
      {view === "table" ? (
        <PartsTable rows={rows} onRows={onRows} duration={duration} disabled={disabled} showAll={showAll} now={now} onPlay={onPlay} />
      ) : (
        <div className={`ct-pe__textwrap${textBad && !check.empty ? " is-bad" : !check.empty ? " is-ok" : ""}`}>
          <textarea className="qt-textarea ct-pe__text" value={text} disabled={disabled || aiBusy} spellCheck={false} placeholder={PLACEHOLDER}
                    rows={Math.min(16, Math.max(5, text.split("\n").length + 1))} aria-label="Các đoạn cắt — mỗi dòng một đoạn, hoặc gõ tự do rồi bấm AI viết lại"
                    aria-invalid={textBad && !check.empty} onChange={(e) => changeText(e.target.value)} />
          <div className="ct-pe__status" aria-live="polite">
            {check.problems.length > 0 && (
              <div className="ct-pe__ai">
                <span>Chưa đúng định dạng? Gõ tự do cũng được — AI viết lại cho đúng, <b>giữ y giờ và tiêu đề bạn gõ</b>, không tự chọn đoạn.</span>
                <button type="button" className="qt-btn qt-btn--small" disabled={disabled || aiBusy} aria-busy={aiBusy} onClick={() => void rewrite()}>
                  {aiBusy ? "⏳ AI đang viết lại…" : "✨ AI viết lại đúng định dạng"}
                </button>
              </div>
            )}
            {aiNotes.length > 0 && (
              <ul className="ct-pe__ainotes" aria-label="Cần kiểm lại sau khi AI viết lại">
                {aiNotes.map((n, k) => <li key={k}>⚠ {n}</li>)}
              </ul>
            )}
            {typed !== null && !aiBusy && (
              <p className="ct-pe__back"><button type="button" className="qt-link" disabled={disabled} onClick={backToTyped}>↶ Về chữ bạn gõ</button></p>
            )}
            {check.problems.length > 0 && !allFree && (
              <ul className="ct-pe__problems">
                {check.problems.slice(0, SHOW_PROBLEMS).map((p, k) => <li key={k}>{p.line ? `Dòng ${p.line}: ` : ""}{p.message}</li>)}
                {check.problems.length > SHOW_PROBLEMS && <li>…và {check.problems.length - SHOW_PROBLEMS} lỗi khác</li>}
              </ul>
            )}
            {!check.empty && !check.problems.length && (
              <p className="ct-pe__ok">✓ {check.parts.length} đoạn đúng định dạng · tổng {clockText(total)} — đã điền vào Bảng</p>
            )}
            <p className="ct-pe__hint" title="Giờ là phút:giây (hoặc giờ:phút:giây). Tiêu đề phụ không bắt buộc, đặt sau dấu “ - ”.">
              Mỗi dòng một đoạn: <code>{LIST_SHAPE}</code> — hoặc gõ tự do rồi bấm ✨ AI viết lại
              {check.empty && !disabled && <button type="button" className="qt-link" onClick={() => changeText(LIST_SAMPLE)}>Điền mẫu để sửa</button>}
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
