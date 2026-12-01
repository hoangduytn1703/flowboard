import type { DubReview, DubReviewItem } from "../../../api/dub";

export interface ReviewCtl {
  /** run the check over the lines as they are now */
  run: () => void;
  busy: boolean;
  result: DubReview | null;
  /** a line's text now (a suggestion only applies while the line still says what was checked) */
  current: (line: number) => string | undefined;
  /** lines whose suggestion the seller set aside ("Bỏ qua"); a taken one is seen from the line's own text */
  skipped: Record<number, true>;
  /** put these lines' suggestions in (one undo step) */
  use: (lines: number[]) => void;
  skip: (line: number) => void;
  /** select the line and go to it */
  pick: (line: number) => void;
  close: () => void;
  /** why the check cannot run here ("" = it can) */
  blocked: string;
}

/**
 * "🔍 AI rà chất lượng" (top of the "📜 Các câu" tab) — optional: nothing runs until the button is pressed, and nothing
 * changes until a suggestion is taken. The AI reads the whole translation and lists the lines that read wrong (meaning,
 * too literal, unnatural, forms of address, too long for their time) with a better line; the measured problems of the
 * last export (a voice sped up a lot, a silent line, a subtitle too fast to read) come in the same list.
 */
export function ReviewPanel({ ctl, readOnly }: { ctl: ReviewCtl; readOnly: boolean }) {
  const { result, skipped } = ctl;
  // taken = the line now says the suggestion (Ctrl+Z puts the old line back and the suggestion is open again)
  const taken = (it: DubReviewItem) => !!it.fix && ctl.current(it.line) === it.fix;
  const live = (it: DubReviewItem) => !!it.fix && !skipped[it.line] && ctl.current(it.line) === it.text;
  const open = result?.items.filter(live) ?? [];
  return (
    <section className="dx-insp__sec dx-review">
      <div className="dx-names__head">
        <strong>🔍 AI rà chất lượng <small className="dx-review__opt">không bắt buộc</small></strong>
        <button type="button" className="qt-btn qt-btn--small qt-btn--accent" disabled={readOnly || ctl.busy || !!ctl.blocked}
                onClick={ctl.run} title={ctl.blocked || "AI đọc lại cả bản dịch: chỉ ra câu dịch sát chữ, sai nghĩa, chưa tự nhiên, dài quá so với thời gian — kèm câu đề xuất"}>
          {ctl.busy ? "AI đang rà…" : result ? "↻ Rà lại" : "Rà bản dịch & giọng đọc"}
        </button>
      </div>
      {!result && (
        <p className="dx-insp__tip">
          {ctl.blocked || "Tuỳ chọn — chỉ chạy khi bấm. Bản dịch miễn phí đôi khi sát chữ quá; AI đọc lại cả bản dịch, chỉ ra câu nên sửa kèm câu đề xuất, và báo câu giọng phải đọc vội / để im. Không câu nào tự đổi: bấm “Dùng” ở câu nào thì câu đó mới thay."}
        </p>
      )}
      {result && (
        <>
          <div className="dx-review__sum">
            <span>
              Đã rà {result.checked} câu · {result.items.length ? <><strong>{result.items.length}</strong> câu nên xem lại</> : "không thấy câu nào cần sửa"}
              {open.length > 0 && ` · ${open.length} câu có đề xuất`}
            </span>
            <span className="dx-review__sumbtns">
              {open.length > 1 && (
                <button type="button" className="qt-btn qt-btn--small" disabled={readOnly} onClick={() => ctl.use(open.map((it) => it.line))}
                        title="Thay mọi câu còn đề xuất bằng câu AI viết — một bước, Ctrl+Z để bỏ">✓ Dùng cả {open.length} đề xuất</button>
              )}
              <button type="button" className="qt-link" onClick={ctl.close}>Ẩn</button>
            </span>
          </div>
          {result.note && <p className="dx-names__note">{result.note}</p>}
          {result.items.length > 0 && (
            <ol className="dx-review__list">
              {result.items.map((it) => {
                const state = taken(it) ? "used" : skipped[it.line] ? "skipped" : "";
                const changed = !state && ctl.current(it.line) !== it.text;
                return (
                  <li key={it.line} className={state ? `is-${state}` : changed ? "is-stale" : ""}>
                    <div className="dx-review__top">
                      <button type="button" className="dx-review__no" onClick={() => ctl.pick(it.line)} title="Chọn câu này và tua tới đó">
                        Câu {it.line + 1}
                      </button>
                      {it.labels.map((l, k) => <span key={k} className={`dx-review__chip dx-review__chip--${it.kinds[k]}`}>{l}</span>)}
                    </div>
                    {it.notes.map((n, k) => <p key={k} className="dx-review__note">{n}</p>)}
                    {it.src && <p className="dx-review__src" title="Câu gốc">{it.src}</p>}
                    {it.fix ? (
                      <div className="dx-review__diff">
                        <p className="dx-review__old"><span>Hiện tại</span>{it.text}</p>
                        <p className="dx-review__new"><span>Đề xuất</span>{it.fix}</p>
                      </div>
                    ) : (
                      <p className="dx-review__old"><span>Câu</span>{it.text}</p>
                    )}
                    <div className="dx-review__btns">
                      {state === "used" ? <span className="dx-review__done">✓ Đã dùng — Ctrl+Z để bỏ</span>
                        : state === "skipped" ? <span className="dx-review__done">Đã bỏ qua</span>
                          : changed ? <span className="dx-review__done">Câu đã sửa khác — bỏ qua đề xuất</span>
                            : it.fix ? (
                              <>
                                <button type="button" className="qt-btn qt-btn--small qt-btn--accent" disabled={readOnly} onClick={() => ctl.use([it.line])}>Dùng</button>
                                <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" disabled={readOnly} onClick={() => ctl.skip(it.line)}>Bỏ qua</button>
                              </>
                            ) : (
                              <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" onClick={() => ctl.pick(it.line)}>Sửa câu này</button>
                            )}
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
          {open.length === 0 && result.items.some(taken) && (
            <p className="dx-insp__tip">Đã thay xong — bấm “Xuất lại video” để giọng đọc / phụ đề theo câu mới.</p>
          )}
        </>
      )}
    </section>
  );
}
