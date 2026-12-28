import { useEffect, useRef, useState } from "react";
import { linkCaptions, type LinkCaptions } from "../../api/cut";

const LANGS: Record<string, string> = { vi: "tiếng Việt", en: "tiếng Anh", zh: "tiếng Trung", ja: "tiếng Nhật", ko: "tiếng Hàn", th: "tiếng Thái",
  id: "tiếng Indonesia", es: "tiếng Tây Ban Nha", fr: "tiếng Pháp", de: "tiếng Đức", pt: "tiếng Bồ Đào Nha", ru: "tiếng Nga", hi: "tiếng Hindi", it: "tiếng Ý" };
export const langLabel = (code: string) => LANGS[code] ?? (code ? `tiếng ${code}` : "");
const NOT_KNOWN: LinkCaptions = { known: false, has: false, language: "", duration_s: 0 };

export function isYoutube(url: string): boolean {
  try { const h = new URL(url).hostname.toLowerCase(); return h === "youtu.be" || h === "youtube.com" || h.endsWith(".youtube.com"); } catch { return false; }
}

/** How long hearing takes on this machine, said before the seller asks for it. */
function hearingTime(seconds: number, slow: boolean): string {
  if (!slow) return "chờ thêm một chút";
  const m = seconds / 60;
  if (!m) return "máy này không có card nên phải chờ vài phút";
  // measured 28/12 on a 12-thread processor: 88 s for a 9-minute video; weaker ones take a few times that
  const from = Math.max(1, Math.round(m / 6));
  return `máy này phải chờ thêm khoảng ${from}–${Math.max(from + 1, Math.round(m / 2))} phút`;
}

/** What each YouTube link of the form says about its captions; undefined = still being looked at. Asked once per link. */
export function useLinkCaptions(links: string[]): Record<string, LinkCaptions | undefined> {
  const [seen, setSeen] = useState<Record<string, LinkCaptions>>({});
  const asked = useRef<Set<string>>(new Set());
  const key = [...new Set(links.filter(isYoutube))].join("\n");
  useEffect(() => {
    const t = window.setTimeout(() => {
      for (const url of key ? key.split("\n") : []) {
        if (asked.current.has(url)) continue;
        asked.current.add(url);
        void linkCaptions(url).catch(() => NOT_KNOWN).then((r) => setSeen((m) => ({ ...m, [url]: r })));
      }
    }, 400);
    return () => window.clearTimeout(t);
  }, [key]);
  return seen;
}

/**
 * Under one link of the form: does this video have captions, and if so, should the AI listen to it anyway (default no)?
 * Every video has its own answer. ``many`` = several links: the answers are one short row each.
 */
export function CaptionsAsk({ url, info, listen, onListen, canHear, slow, many }: {
  url: string; info: LinkCaptions | undefined; listen: boolean; onListen: (on: boolean) => void; canHear: boolean; slow: boolean; many: boolean;
}) {
  if (!/^https?:\/\/\S+\.\S+/i.test(url)) return null;
  if (!isYoutube(url)) return many && canHear ? <p className="ct-caps ct-caps--line">🎧 AI sẽ nghe lời video này</p> : null;
  if (!info) return <p className="ct-caps ct-caps--line" role="status">📝 Đang xem video đã có sẵn phụ đề chưa…</p>;
  if (info.known && !info.has) return canHear ? <p className="ct-caps ct-caps--line">🎧 Chưa có phụ đề, AI sẽ nghe lời video này</p> : null;
  const lang = langLabel(info.language);
  const head = info.has ? `Video này đã có sẵn phụ đề${lang ? ` ${lang}` : ""}.` : "Chưa xem được video này có sẵn phụ đề không. Nếu có, tool sẽ dùng luôn.";
  if (!canHear) return <p className="ct-caps ct-caps--line">📝 {head}</p>;
  const time = hearingTime(info.duration_s, slow);
  const options = [
    { on: false, title: "Không cần, dùng phụ đề có sẵn", short: "Không cần", hint: "Có lời ngay sau khi tải xong" },
    { on: true, title: "Có, nghe lại cho chắc", short: "Có, nghe lại", hint: `AI nghe thẳng tiếng trong video · ${time}` },
  ];
  if (many) {
    return (
      <div className="ct-caps ct-caps--row" role="radiogroup" aria-label={`${head} Bạn có muốn AI nghe lại không?`}>
        <span>📝 {info.has ? `Có sẵn phụ đề${lang ? ` ${lang}` : ""}` : "Chưa rõ có phụ đề không"}. AI nghe lại?</span>
        <span className="ct-caps__seg">
          {options.map((o) => (
            <label key={o.short} className={listen === o.on ? "is-on" : ""} title={o.hint}>
              <input type="radio" name={`ct-captions-${url}`} checked={listen === o.on} onChange={() => onListen(o.on)} />
              {o.short}
            </label>
          ))}
        </span>
        {listen && <small>{time.charAt(0).toUpperCase() + time.slice(1)}</small>}
      </div>
    );
  }
  return (
    <fieldset className="ct-caps">
      <legend className="ct-caps__q">📝 {info.has ? "Tin vui: v" + head.slice(1) : head} <strong>Bạn có muốn AI nghe lại từ đầu không?</strong></legend>
      {options.map((o) => (
        <label key={o.short} className={`ct-caps__opt${listen === o.on ? " is-on" : ""}`}>
          <input type="radio" name="ct-captions" checked={listen === o.on} onChange={() => onListen(o.on)} />
          <span><b>{o.title}</b><small>{o.hint}</small></span>
        </label>
      ))}
    </fieldset>
  );
}
