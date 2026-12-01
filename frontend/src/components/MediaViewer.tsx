import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { create } from "zustand";

/**
 * In-app viewer for one video / picture (✕, Esc or a click outside closes it).
 *
 * Why: in the desktop app a link to the app's own address replaces the main window (desktop/src-tauri on_new_window),
 * so "▶ Xem" pointing at /media/<id> turned the whole window into the bare video page with no way back — the seller
 * had to quit DFlow (1/12, Cào video kênh). Media is never opened as a page: call openMedia(), and the host below also
 * catches any <a href="/media/…"> click anywhere in the app (unless it is a download link).
 */
export type MediaKind = "video" | "image";

interface Shown {
  src: string;
  kind?: MediaKind;
  title?: string;
}

const useViewer = create<{ shown: Shown | null }>(() => ({ shown: null }));

/** Show a video or a picture over the app (kind unknown → try video, then picture). */
export function openMedia(src: string, opts: { kind?: MediaKind; title?: string } = {}): void {
  useViewer.setState({ shown: { src, ...opts } });
}

export function closeMedia(): void {
  useViewer.setState({ shown: null });
}

/** a click on a link to the app's own media (not a download link) → its URL, else null */
function ownMediaLink(target: EventTarget | null): string | null {
  const a = target instanceof Element ? target.closest("a[href]") : null;
  if (!(a instanceof HTMLAnchorElement) || a.hasAttribute("download")) return null;
  let url: URL;
  try {
    url = new URL(a.href, window.location.href);
  } catch {
    return null;
  }
  if (url.origin !== window.location.origin || !url.pathname.startsWith("/media/")) return null;
  return url.pathname + url.search;
}

export function MediaViewerHost() {
  const shown = useViewer((s) => s.shown);
  const [kind, setKind] = useState<MediaKind>("video");
  const closeRef = useRef<HTMLButtonElement>(null);

  // any link to /media/… anywhere in the app opens here instead of replacing the window
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0) return;
      const src = ownMediaLink(e.target);
      if (!src) return;
      e.preventDefault();
      e.stopPropagation();
      openMedia(src);
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, []);

  useEffect(() => {
    if (!shown) return;
    setKind(shown.kind ?? "video");
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeMedia();
      }
    };
    window.addEventListener("keydown", onKey, true);
    closeRef.current?.focus();
    return () => window.removeEventListener("keydown", onKey, true);
  }, [shown]);

  if (!shown) return null;
  return createPortal(
    <div className="mv-backdrop" role="dialog" aria-modal="true" aria-label={shown.title || "Xem video"}
         onMouseDown={(e) => { if (e.target === e.currentTarget) closeMedia(); }}>
      <div className="mv">
        <div className="mv__bar">
          <span className="mv__title" title={shown.title}>{shown.title || (kind === "video" ? "Xem video" : "Xem ảnh")}</span>
          <span className="mv__hint">Esc để đóng</span>
          <button ref={closeRef} type="button" className="mv__close" onClick={closeMedia} aria-label="Đóng" title="Đóng (Esc)">✕</button>
        </div>
        <div className="mv__body">
          {kind === "video" ? (
            <video key={shown.src} src={shown.src} controls autoPlay playsInline controlsList="nofullscreen"
                   onError={() => { if (!shown.kind) setKind("image"); }} />
          ) : (
            <img key={shown.src} src={shown.src} alt={shown.title || ""} />
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
