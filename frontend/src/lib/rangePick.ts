import type { MouseEvent as ReactMouseEvent } from "react";

/**
 * Picking items in a grid with the keyboard's help, the way mail and file lists do it:
 *  - a plain click, Ctrl or ⌘ + click turns one item on / off;
 *  - Shift + click turns every item between the last one clicked and this one to the clicked item's new state
 *    (the whole range on, or the whole range off).
 * ``order`` is every item of the list in the order shown (all pages, not only the visible one), ``anchor`` the last item
 * clicked (null at first). Items beyond ``max`` are left as they were.
 */
export function rangePick<K>(picked: ReadonlySet<K>, order: readonly K[], anchor: K | null, id: K, shift: boolean, max = Infinity): Set<K> {
  const next = new Set(picked);
  const on = !picked.has(id);
  const a = shift && anchor !== null ? order.indexOf(anchor) : -1;
  const b = order.indexOf(id);
  const range = a >= 0 && b >= 0 ? order.slice(Math.min(a, b), Math.max(a, b) + 1) : [id];
  for (const k of range) {
    if (!on) next.delete(k);
    else if (next.size < max || next.has(k)) next.add(k);
  }
  return next;
}

/** Shift + mouse down would start selecting the page's text: keep the click, drop the text selection. */
export function noShiftSelect(e: ReactMouseEvent) {
  if (e.shiftKey) e.preventDefault();
}

/** The Shift key of a click, read from a checkbox's change event too (React fires it from the click). */
export function shiftOf(e: { nativeEvent?: Event; shiftKey?: boolean }): boolean {
  if (typeof e.shiftKey === "boolean") return e.shiftKey;
  const n = e.nativeEvent as globalThis.MouseEvent | undefined;
  return !!n && "shiftKey" in n && !!n.shiftKey;
}
