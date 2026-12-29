import { useState } from "react";
import { canvasSize, layoutBlurs, normStretch, STRETCH_MAX, STRETCH_MIN, type DubLayout, type DubStretch } from "../../../api/dub";
import { TickRange } from "../../../components/TickRange";
import { pictureBox } from "../../../remotion/canvasGeom";

const MIN_PC = STRETCH_MIN * 100, MAX_PC = STRETCH_MAX * 100;
const DIRS = {
  h: [
    { key: "both", label: "↕ Cả hai phía", hint: "Giãn đều lên trên và xuống dưới" },
    { key: "up", label: "↑ Lên", hint: "Mép dưới đứng yên, video giãn lên trên" },
    { key: "down", label: "↓ Xuống", hint: "Mép trên đứng yên, video giãn xuống dưới" },
  ],
  w: [
    { key: "both", label: "↔ Cả hai phía", hint: "Giãn đều sang trái và sang phải" },
    { key: "left", label: "← Trái", hint: "Mép phải đứng yên, video giãn sang trái" },
    { key: "right", label: "→ Phải", hint: "Mép trái đứng yên, video giãn sang phải" },
  ],
} as const;

/** The exact percentage: typed, or stepped with the arrows. A half-typed number is left alone until it is in range. */
function PercentBox({ value, onChange, disabled, label }: { value: number; onChange: (v: number) => void; disabled: boolean; label: string }) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = Math.round(value * 100);
  // the typed text stays while it is half done; once it is a usable number, the real value wins (the other slider moved
  // this one along, an undo)
  const typed = draft === null || draft === "" ? NaN : Math.round(Number(draft));
  const kept = draft !== null && !(typed >= MIN_PC && typed <= MAX_PC && typed !== shown);
  return (
    <span className="dx-stretch__pc">
      <input type="number" inputMode="numeric" min={MIN_PC} max={MAX_PC} step={1} disabled={disabled} aria-label={`${label}, phần trăm`}
             value={kept ? draft! : String(shown)}
             onFocus={(e) => e.currentTarget.select()}
             onChange={(e) => {
               setDraft(e.target.value);
               const n = Math.round(Number(e.target.value));
               if (e.target.value !== "" && n >= MIN_PC && n <= MAX_PC) onChange(n / 100);
             }}
             onBlur={() => {
               const n = Math.round(Number(draft));
               if (draft !== null && draft !== "" && Number.isFinite(n) && (n < MIN_PC || n > MAX_PC)) onChange(Math.min(MAX_PC, Math.max(MIN_PC, n)) / 100);
               setDraft(null);
             }} />
      %
    </span>
  );
}

/** "Giãn / thu video": the video itself taller / wider than its own shape, like CapCut's Scale height / Scale width.
 * Each side has its slider, its exact number and the way it grows; "cùng lúc" moves both together. Part of the layout,
 * so a Template and "⇪ Áp cho cả loạt" carry it. */
export function StretchPane({ layout, srcW, srcH, readOnly, onStretch }: {
  layout: DubLayout;
  srcW: number;
  srcH: number;
  readOnly: boolean;
  onStretch: (s: DubStretch | null, coalesce?: string) => void;
}) {
  const s = layout.stretch ?? null;
  // the direction picked while the video is still at 100 % (nothing to save yet)
  const [dir, setDir] = useState<Pick<DubStretch, "ax" | "ay">>({ ax: "both", ay: "both" });
  const [together, setTogether] = useState(false);
  const w = s?.w ?? 1, h = s?.h ?? 1, ax = s?.ax ?? dir.ax, ay = s?.ay ?? dir.ay;

  function size(patch: { w?: number; h?: number }, key: string) {
    setDir({ ax, ay });
    const v = patch.w ?? patch.h ?? 1;
    onStretch(normStretch({ ax, ay, ...(together ? { w: v, h: v } : { w, h, ...patch }) }), key);
  }
  function way(patch: Partial<Pick<DubStretch, "ax" | "ay">>) {
    setDir({ ax, ay, ...patch });
    if (s) onStretch(normStretch({ ...s, ...patch }));
  }
  function link(on: boolean) {
    setTogether(on);
    if (on && s && w !== h) { const v = h !== 1 ? h : w; onStretch(normStretch({ ...s, w: v, h: v })); }
  }

  // a shrunk video with no background chosen leaves black around it
  const out = canvasSize(srcW, srcH, layout.canvas);
  const at = s ? pictureBox(srcW, srcH, out.w, out.h, layout.canvas, s).shown : null;
  const bare = !!at && (!layout.canvas || layout.canvas.fit === "crop") && (at.x > 0.002 || at.y > 0.002 || at.x + at.w < 0.998 || at.y + at.h < 0.998);

  const row = (side: "h" | "w", label: string, value: number, way1: string, onWay: (k: string) => void) => (
    <div className="dx-stretch__side" role="group" aria-label={label}>
      <span className="dx-stretch__name">{label}</span>
      <div className="dx-stretch__line">
        <TickRange min={STRETCH_MIN} max={STRETCH_MAX} step={0.01} value={value} disabled={readOnly} every={0.25} marks={[1]} snap={0.02}
                   ariaLabel={label} onChange={(v) => size(side === "h" ? { h: v } : { w: v }, `stretch-${side}`)} />
        <PercentBox value={value} disabled={readOnly} label={label}
                    onChange={(v) => size(side === "h" ? { h: v } : { w: v }, `stretch-${side}`)} />
      </div>
      <div className="dx-format__chips">
        {DIRS[side].map((d) => (
          <button key={d.key} type="button" className={`dx-format__chip dx-format__chip--sm${way1 === d.key ? " is-on" : ""}`} disabled={readOnly}
                  aria-pressed={way1 === d.key} title={d.hint} onClick={() => onWay(d.key)}>{d.label}</button>
        ))}
      </div>
    </div>
  );

  return (
    <div className="dx-adjust dx-stretch" role="group" aria-label="Giãn / thu video">
      <div className="dx-adjust__head">
        <span className="dx-format__label">Giãn / thu video</span>
        {s && <button type="button" className="qt-link" disabled={readOnly} onClick={() => onStretch(null)}>↺ Về như gốc</button>}
      </div>
      {row("h", "Giãn dọc", h, ay, (k) => way({ ay: k as DubStretch["ay"] }))}
      {row("w", "Giãn ngang", w, ax, (k) => way({ ax: k as DubStretch["ax"] }))}
      <label className="dx-stretch__both">
        <input type="checkbox" checked={together} disabled={readOnly} onChange={(e) => link(e.target.checked)} />
        Kéo dọc và ngang cùng lúc
      </label>
      <small className="dx-stretch__note">Chỉ giãn video. Chữ, phụ đề và nhân vật giữ nguyên.</small>
      {bare && <small className="dx-format__warn">Video nhỏ hơn khung nên phần trống sẽ màu đen. Muốn đẹp hơn thì chọn một nền ở trên.</small>}
      {s && layoutBlurs(layout).length > 0 && <small className="dx-format__warn">Vùng mờ không chạy theo video, bạn xem lại chỗ che chữ gốc nhé.</small>}
    </div>
  );
}
