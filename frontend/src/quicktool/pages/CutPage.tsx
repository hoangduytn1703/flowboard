import { Fragment, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { announceRunning } from "../../components/BackgroundTasks";
import { askConfirm } from "../../components/Dialogs";
import { SaveButton, ZipSaveButton } from "../../components/ZipSaveButton";
import {
  getDefaultLook, getDubJob, linksIn, listLookPresets, normAdjust, normSpeed, normVolume, SPEED_MARKS, SPEED_MAX, SPEED_MIN, speedLabel, VOLUME_MARKS, VOLUME_MAX, volumeLabel, subLangName, uploadDubVideo,
  type DecorPreset, type DubCutRow,
} from "../../api/dub";
import { TickRange } from "../../components/TickRange";
import { StopButton } from "../../components/StopButton";
import { FreeUpButton } from "../../components/FreeUpSpace";
import {
  cutAgain, cutNow, deleteCutSessions, getCutStatus, hearCut, isBusy, isHearing, LENGTHS, listCutParts, listCutSessions,
  listCutPrompts, pipeText, startCut, stopCut, suggestCut,
  type CutPartView, type CutPrompt, type CutSession, type CutToolStatus,
} from "../../api/cut";
import { grabMedia } from "../../api/grab";
import { ChannelPicker } from "../channels/ChannelPicker";
import { editPath, MAX_EDIT_TOGETHER } from "../../api/edit";
import { fmtClock } from "../dub/editor/CutPane";
import { PageEmpty, PageLoading } from "../PageState";
import { CaptionsAsk, langLabel, useLinkCaptions } from "../cut/CaptionsAsk";
import { AiPickFields, aiLabel, aiRequest, cleanMin, CUSTOM, loadAiPick, saveAiPick, type AiPick } from "../cut/AiPick";
import { newRow, planParts, rowsFrom, type PlanRow } from "../cut/PartsTable";
import { PartsEditor, type TextState } from "../cut/PartsEditor";
import { clockText } from "../cut/MinSec";
import { toast } from "../../store/toast";
import "../dub.css";
import { setGain } from "../../lib/audioBoost";
import "../posts.css";
import "../cut.css";
import { takeHandoff } from "../sources/handoff";
import { VideoToolsTabs } from "../VideoToolsTabs";

const MAX_LINKS = 10;
const WORKING = ["queued", "running", "rendering"];
const DEFAULT_LANGS = ["Việt", "Tây Ban Nha", "Anh"];
const errMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));
function copyText(text: string, ok: string) {
  void navigator.clipboard.writeText(text).then(() => toast.success(ok)).catch(() => toast.error("Không copy được — bôi đen rồi Ctrl+C."));
}

interface UpFile { key: string; name: string; media_id?: string; busy: boolean; error?: string }

const MODE_KEY = "flowboard.cut.mode";
/** "✨ AI phân tích": download + hear + the AI picks the parts at once · "✂️ Tự cắt": download (heard behind), the seller's parts */
type StartMode = "ai" | "self";
const START_MODES: { key: StartMode; label: string; hint: string }[] = [
  { key: "ai", label: "✨ AI phân tích", hint: "Tool tải video, nghe lời rồi AI chọn sẵn các đoạn — bạn xem, sửa rồi bấm Cắt." },
  { key: "self", label: "✂️ Tự cắt", hint: "Tool tải video về và nghe lời ở phía sau. Bạn gõ các đoạn trên thẻ của video (gõ tự do cũng được, AI viết lại đúng định dạng) — cắt đúng y các đoạn bạn gõ." },
];

function hostOf(url: string | null): string {
  if (!url) return "";
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return ""; }
}
function sessionName(s: CutSession): string {
  return s.title || hostOf(s.url) || "Video";
}

/**
 * "✂️ Cắt video": paste links (or pick files) → one press → many short videos, no dubbing. The AI picks the parts from
 * what is said (its own pick, or the seller's request), or the video is spread evenly. Every part is a clip in "Clip của
 * tôi" and opens in the editor (subtitles from the words heard or translated, format + background, blur, frame, key
 * moments) — one video, or all of them at once ("⇪ Áp cho cả loạt"). Dubbing is a separate step ("🎙 Lồng tiếng").
 */
export function CutPage() {
  const navigate = useNavigate();
  useEffect(() => { document.title = "Cắt video · DFlow"; }, []);
  const [params, setParams] = useSearchParams();
  const [status, setStatus] = useState<CutToolStatus | null>(null);
  const [sessions, setSessions] = useState<CutSession[] | null>(null);
  const [links, setLinks] = useState<string[]>([""]);
  /** the YouTube links with captions the AI hears anyway — each video has its own answer (default: no) */
  const [listen, setListen] = useState<string[]>([]);
  const [files, setFiles] = useState<UpFile[]>([]);
  // saved cut prompts (with the account): each analysed video's editor picks from them
  const [prompts, setPrompts] = useState<CutPrompt[]>([]);
  const [channelId, setChannelId] = useState<number | null>(null);
  // "★ Template": the saved look (9:16 frame, background, sticker, blur boxes…) every part is rendered in;
  // the default one is pre-picked, like the dubbing form
  const [looks, setLooks] = useState<DecorPreset[]>([]);
  const [lookId, setLookId] = useState<number | null>(null);
  const [starting, setStarting] = useState(false);
  const [mode, setModeState] = useState<StartMode>(() => {
    try { return window.localStorage.getItem(MODE_KEY) === "now" || window.localStorage.getItem(MODE_KEY) === "self" ? "self" : "ai"; } catch { return "ai"; }
  });
  const setMode = (m: StartMode) => {
    setModeState(m);
    try { window.localStorage.setItem(MODE_KEY, m); } catch { /* private window */ }
  };
  // how the AI picks the parts of the videos sent to "✨ AI phân tích" (the choice used last time; changed on a card too)
  const [ai, setAi] = useState<AiPick>(() => loadAiPick());
  // videos ticked on any card of the page (their editing jobs): "✏️ Chỉnh N video" opens them all side by side
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  const pickParts = (ids: string[], on: boolean) => setPicked((cur) => {
    const n = new Set(cur);
    for (const id of ids) { if (on) n.add(id); else n.delete(id); }
    return n;
  });
  const fileInput = useRef<HTMLInputElement>(null);
  const linkInputs = useRef<(HTMLInputElement | null)[]>([]);
  const cardRefs = useRef<Record<string, HTMLElement | null>>({});

  useEffect(() => {
    void getCutStatus().then(setStatus).catch(() => setStatus({ whisper: false, whisper_reason: "", remotion: false, max_minutes: 60,
      max_links: MAX_LINKS, max_parts: 30, prompt_max: 4000, default_min: 30, default_max: 60 }));
    void listLookPresets().then(setLooks).catch(() => setLooks([]));
    // the saved prompts arrive after the page opens: the one used last time fills an empty request
    void listCutPrompts().then((list) => {
      setPrompts(list);
      setAi((cur) => (cur.prompt ? cur : { ...cur, ...(({ prompt, promptId }) => ({ prompt, promptId }))(loadAiPick(list)) }));
    }).catch(() => undefined);
    void getDefaultLook().then((d) => setLookId(d.id)).catch(() => undefined);
  }, []);
  function refresh() {
    void listCutSessions().then(setSessions).catch((e) => { toast.error(errMessage(e)); setSessions((s) => s ?? []); });
  }
  const anyBusy = (sessions ?? []).some((s) => isBusy(s) || isHearing(s)) || (sessions ?? []).some((s) => s.parts.some((p) => p.status && WORKING.includes(p.status)));
  useEffect(() => {
    refresh();
    const t = window.setInterval(refresh, anyBusy ? 3000 : 15000);
    return () => window.clearInterval(t);
  }, [anyBusy]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── editing happens in "🎞 Chỉnh sửa video" ─────────────────────────────
  const BACK = { state: { back: "/tools/cut" } };
  // an old link /tools/cut?job=<part>[&run=<run>][&parts=<job ids>]: sent on to the editor with the same videos
  const wantJob = params.get("job");
  const wantRun = params.get("run");
  const wantParts = params.get("parts");
  useEffect(() => {
    if (!wantJob) return;
    let gone = false;
    void (async () => {
      try {
        let ids = wantParts ? wantParts.split(",") : [];
        if (!ids.length) {
          const run = wantRun || (await getDubJob(wantJob)).cut?.run_id || "";
          ids = run ? (await listCutParts({ run })).map((x) => x.job_id) : [wantJob];
        }
        if (!gone) navigate(editPath(ids.length ? ids : [wantJob], wantJob), { replace: true, ...BACK });
      } catch (e) {
        if (!gone) { toast.error(errMessage(e)); setParams({}, { replace: true }); }
      }
    })();
    return () => { gone = true; };
  }, [wantJob, wantRun, wantParts]); // eslint-disable-line react-hooks/exhaustive-deps

  /** "✏️ Chỉnh": this part with the other parts of its video (or only the ticked ones) in the editor. */
  function openEditor(part: { job_id: string }, s: CutSession, only?: string[]) {
    const ids = only && only.length > 1 ? only : s.parts.filter((p) => p.job_id && p.status !== "missing").map((p) => p.job_id);
    navigate(editPath(ids.includes(part.job_id) ? ids : [part.job_id, ...ids], part.job_id), BACK);
  }
  /** "✏️ Chỉnh N video" with videos ticked on several cards. */
  function openEditorMany(ids: string[]) {
    if (!ids.length) return;
    if (ids.length > MAX_EDIT_TOGETHER) toast.warning(`Mở ${MAX_EDIT_TOGETHER} video đầu — trình chỉnh sửa nhận tối đa ${MAX_EDIT_TOGETHER} video một lượt.`);
    navigate(editPath(ids), BACK);
  }

  // ── the form ─────────────────────────────────────────────────────────────
  const cleanLinks = links.map((l) => l.trim()).filter(Boolean);
  const captionsOf = useLinkCaptions(cleanLinks);
  const listenTo = listen.filter((u) => cleanLinks.includes(u));
  const readyFiles = files.filter((f) => f.media_id);
  const count = cleanLinks.length + readyFiles.length;
  function setLinkAt(i: number, value: string) {
    const found = linksIn(value);
    if (found.length > 1) {
      const next = [...links.slice(0, i), ...found, ...links.slice(i + 1)].filter((x, k, a) => x.trim() || k === a.length - 1);
      setLinks(next.slice(0, MAX_LINKS));
      if (links.length + found.length - 1 > MAX_LINKS) toast.warning(`Tối đa ${MAX_LINKS} link một lần.`);
      return;
    }
    setLinks(links.map((l, k) => (k === i ? value : l)));
  }
  function addLinkRow(after: number) {
    if (links.length >= MAX_LINKS) return;
    const next = [...links.slice(0, after + 1), "", ...links.slice(after + 1)];
    setLinks(next);
    window.setTimeout(() => linkInputs.current[after + 1]?.focus(), 0);
  }
  function removeLinkRow(i: number) {
    setLinks(links.length > 1 ? links.filter((_, k) => k !== i) : [""]);
  }
  async function addFiles(list: FileList | null) {
    const picked = Array.from(list ?? []).filter((f) => f.type.startsWith("video/") || /\.(mp4|mov|webm|mkv)$/i.test(f.name));
    if (!picked.length) return;
    const room = MAX_LINKS - cleanLinks.length - files.length;
    if (picked.length > room) toast.warning(`Tối đa ${MAX_LINKS} video một lần.`);
    const items = picked.slice(0, Math.max(0, room)).map((f) => ({ file: f, item: { key: `${f.name}-${f.size}-${Math.random()}`, name: f.name, busy: true } as UpFile }));
    setFiles((fs) => [...fs, ...items.map((x) => x.item)]);
    for (const { file, item } of items) {
      try {
        const r = await uploadDubVideo(file);
        setFiles((fs) => fs.map((x) => (x.key === item.key ? { ...x, busy: false, media_id: r.media_id } : x)));
      } catch (e) {
        setFiles((fs) => fs.map((x) => (x.key === item.key ? { ...x, busy: false, error: errMessage(e) } : x)));
      }
    }
  }

  // /tools/cut?grab=<ids>: videos downloaded on "📡 Cào video kênh" — they join the form as files
  const wantGrab = params.get("grab");
  useEffect(() => {
    if (!wantGrab) return;
    const ids = wantGrab.split(",").map(Number).filter((n) => n > 0).slice(0, MAX_LINKS);
    void grabMedia(ids).then((ms) => {
      if (!ms.length) { toast.warning("Các video này chưa tải về máy — tải ở trang Cào video kênh trước."); return; }
      setFiles(ms.map((m) => ({ key: `grab-${m.id}`, name: m.name, media_id: m.media_id, busy: false })));
      setLinks([""]);
      toast.info(`Đã nhận ${ms.length} video từ Cào video kênh — bấm 🔍 Phân tích để chọn đoạn cắt.`);
    }).catch((e) => toast.error(errMessage(e)));
    const next = new URLSearchParams(params);
    next.delete("grab");
    setParams(next, { replace: true });
  }, [wantGrab]); // eslint-disable-line react-hooks/exhaustive-deps

  // sent over from "📥 Thêm video": links and videos already here (files / clips) fill the form
  useEffect(() => {
    const h = takeHandoff("cut");
    if (!h) return;
    const vids = h.videos.slice(0, MAX_LINKS).map((v, k) => ({ key: `hub-${k}-${v.media_id}`, name: v.name, media_id: v.media_id, busy: false }));
    setFiles(vids);
    const room = Math.max(0, MAX_LINKS - vids.length);
    setLinks(h.links.length && room ? h.links.slice(0, room) : [""]);
  }, []);

  /** "✨ AI phân tích": download + hear, then the AI picks the parts (the card waits for review, nothing is cut yet).
   *  "✂️ Tự cắt": download only; the card takes the seller's parts at once. */
  async function start() {
    if (!count || starting) return;
    if (mode === "ai" && ai.how === "prompt" && !ai.prompt.trim()) { toast.warning("Gõ yêu cầu cắt (hoặc chọn một prompt đã lưu) trước."); return; }
    setStarting(true);
    const media = readyFiles.map((f) => ({ media_id: f.media_id!, name: f.name }));
    try {
      const r = mode === "self"
        ? await startCut({ links: cleanLinks, media, how: "manual", prompt: "", min_s: 30, max_s: 60, max_parts: 0, review: true,
                           channel_id: channelId, analyze: true, quick: true, look_preset_id: lookId, listen: listenTo })
        : await startCut({ links: cleanLinks, media, ...aiRequest(ai), review: true, channel_id: channelId, look_preset_id: lookId, listen: listenTo });
      if (mode === "ai") saveAiPick(ai);
      const n = r.sessions.length;
      toast.success(mode === "self"
        ? `Đang tải ${n > 1 ? `${n} video` : "video"} về — dán / gõ các đoạn trên thẻ của ${n > 1 ? "từng video" : "video"} ngay bây giờ, tải xong là bấm Cắt.`
        : `Đang phân tích ${n > 1 ? `${n} video (lần lượt)` : "video"} — AI chọn xong thì các đoạn hiện trên thẻ để bạn xem lại rồi bấm Cắt.`);
      setLinks([""]);
      setFiles([]);
      setListen([]);
      announceRunning();
      refresh();
      setParams({ run: r.run_id }, { replace: true });
    } catch (e) {
      toast.error(errMessage(e));
    } finally {
      setStarting(false);
    }
  }

  // ?run= / ?session= (the badge, the assistant): bring that video into view
  const focusRun = params.get("run");
  const focusSession = params.get("session");
  useEffect(() => {
    if (wantJob || !sessions) return;
    const target = sessions.find((s) => s.id === focusSession) ?? sessions.find((s) => s.run_id === focusRun);
    if (target) cardRefs.current[target.id]?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [focusRun, focusSession, !!sessions]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!status || !sessions) return <PageLoading text="Đang mở công cụ cắt video…" />;
  // every cut video on the page that can open in the editor, card by card; the ticked ones among them
  const allParts = sessions.flatMap((s) => s.parts.filter((p) => p.job_id && p.status !== "missing"));
  const pickedAll = allParts.filter((p) => picked.has(p.job_id));
  const allPartsPicked = allParts.length > 0 && pickedAll.length === allParts.length;
  const pickedFrom = sessions.filter((s) => s.parts.some((p) => picked.has(p.job_id))).length;

  if (wantJob) return <PageLoading text="Đang mở trình chỉnh sửa…" />;

  return (
    <>
      <header className="qt-header"><span className="qt-header__crumb">✂️ Cắt video</span></header>
      <VideoToolsTabs />
      <div className="qt-home ct">
        <div className="ct__grid">
          <div className="ct__left">
            <section className="qt-card ct-add">
              <h3 className="qt-card__title">Thêm video để cắt</h3>
              <p className="ct-add__hint">TikTok, Douyin, YouTube, Facebook, Instagram, X · tối đa {status.max_minutes} phút · giữ nguyên tiếng gốc</p>
              {status.slow_reason && <p className="qt-nogpu">🐢 {status.slow_reason}</p>}
              <div className="ct__links">
                {links.map((l, i) => (
                  <Fragment key={i}>
                  <div className="ct__linkrow">
                    <input ref={(el) => { linkInputs.current[i] = el; }} className="qt-input" value={l} placeholder="Dán link video (dán nhiều link một lúc cũng được)"
                           aria-label={`Link video ${i + 1}`} onChange={(e) => setLinkAt(i, e.target.value)}
                           onKeyDown={(e) => {
                             if (e.key === "Enter") { e.preventDefault(); addLinkRow(i); }
                             if (e.key === "Backspace" && !l && links.length > 1) { e.preventDefault(); removeLinkRow(i); window.setTimeout(() => linkInputs.current[Math.max(0, i - 1)]?.focus(), 0); }
                           }} />
                    {(links.length > 1 || l) && <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" aria-label={`Bỏ link ${i + 1}`} title="Bỏ link này" onClick={() => removeLinkRow(i)}>×</button>}
                  </div>
                  <CaptionsAsk url={l.trim()} info={captionsOf[l.trim()]} many={cleanLinks.length > 1} canHear={status.whisper} slow={!!status.slow_reason}
                               listen={listen.includes(l.trim())}
                               onListen={(on) => setListen((cur) => (on ? [...cur.filter((u) => u !== l.trim()), l.trim()] : cur.filter((u) => u !== l.trim())))} />
                  </Fragment>
                ))}
              </div>
              <div className="ct__row">
                <button type="button" className="qt-btn qt-btn--small" disabled={links.length + files.length >= MAX_LINKS} onClick={() => addLinkRow(links.length - 1)}>＋ Thêm link</button>
                <input ref={fileInput} type="file" accept="video/*" multiple hidden onChange={(e) => { void addFiles(e.target.files); e.target.value = ""; }} />
                <button type="button" className="qt-btn qt-btn--small" onClick={() => fileInput.current?.click()}>📁 Chọn file video…</button>
              </div>
              {files.length > 0 && (
                <ul className="ct__files">
                  {files.map((f) => (
                    <li key={f.key}>
                      <span className="ct__fname">🎬 {f.name}</span>
                      <small className={f.error ? "ct__err" : ""}>{f.busy ? "đang tải lên…" : f.error ? f.error : "sẵn sàng"}</small>
                      <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" aria-label={`Bỏ ${f.name}`} onClick={() => setFiles((fs) => fs.filter((x) => x.key !== f.key))}>×</button>
                    </li>
                  ))}
                </ul>
              )}

              <div className="ct-mode" role="radiogroup" aria-label="Chọn đoạn bằng">
                {START_MODES.map((m) => (
                  <label key={m.key} className={`ct-mode__opt${mode === m.key ? " is-on" : ""}`}>
                    <input type="radio" name="ct-start-mode" checked={mode === m.key} onChange={() => setMode(m.key)} />
                    {m.label}
                  </label>
                ))}
              </div>
              <p className="ct-mode__hint">{START_MODES.find((m) => m.key === mode)?.hint}</p>
              {mode === "ai" && (
                <details className="ct-fold">
                  <summary>Cách AI chọn <small>{aiLabel(ai, prompts)}</small></summary>
                  <AiPickFields value={ai} onChange={setAi} prompts={prompts} onPrompts={setPrompts} langs={status.title_langs ?? DEFAULT_LANGS}
                                promptMax={status.prompt_max} compact />
                </details>
              )}
              <details className="ct-fold">
                <summary>Template & kênh <small>{[looks.find((p) => p.id === lookId)?.name ?? "không template", channelId ? "có gắn kênh" : ""].filter(Boolean).join(" · ")}</small></summary>
                {looks.length > 0 && (
                  <label className="qt-field">
                    <span>Template cho các video cắt ra</span>
                    <select className="qt-input" value={lookId ?? ""} onChange={(e) => setLookId(e.target.value ? Number(e.target.value) : null)}>
                      <option value="">— Không dùng template, để video thô —</option>
                      {looks.map((p) => <option key={p.id} value={p.id}>{p.favorite ? "★ " : ""}{p.name}{p.uses ? ` · dùng ${p.uses} lần` : ""}</option>)}
                    </select>
                    <small className="qt-card__hint">Khung 9:16, nền, logo, vùng mờ… lưu bằng nút ★ Template trong trình chỉnh sửa. Cắt xong mỗi video được áp template này và xuất luôn.</small>
                  </label>
                )}
                <ChannelPicker value={channelId} onChange={setChannelId} label="Lưu clip vào kênh" />
              </details>
              <button type="button" className="qt-btn qt-btn--accent qt-btn--big ct__go"
                      disabled={!count || starting || files.some((f) => f.busy)} onClick={() => void start()}>
                {starting ? "Đang gửi…" : mode === "self" ? `✂️ Tự cắt ${count ? `${count} ` : ""}video` : `✨ Phân tích ${count ? `${count} ` : ""}video`}
              </button>
            </section>
          </div>

          <div className="ct__right">
            <div className="ct__listhead">
              <h3>Video đã cắt</h3>
              <small>{sessions.length ? `${sessions.length} video gốc` : ""}</small>
              {allParts.length > 1 && (
                <div className="ct__pickall" role="group" aria-label="Chọn video ở mọi thẻ">
                  <label className="qt-check" title="Tick mọi video đã cắt của mọi link trên trang">
                    <input type="checkbox" checked={allPartsPicked} onChange={() => pickParts(allParts.map((p) => p.job_id), !allPartsPicked)} />
                    Chọn mọi video ({allParts.length})
                  </label>
                  {pickedAll.length > 0 && (
                    <>
                      <span className="ct__pickcount">đã chọn <strong>{pickedAll.length}</strong>{pickedFrom > 1 ? ` · từ ${pickedFrom} video gốc` : ""}</span>
                      <button type="button" className="qt-btn qt-btn--small qt-btn--accent" onClick={() => openEditorMany(pickedAll.map((p) => p.job_id))}
                              title="Mở trình chỉnh sửa với mọi video đã chọn (ở mọi thẻ): chỉnh một video rồi bấm “⇪ Áp cho cả loạt”">
                        ✏️ Chỉnh {pickedAll.length} video
                      </button>
                      <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" onClick={() => setPicked(new Set())}>Bỏ chọn</button>
                    </>
                  )}
                </div>
              )}
            </div>
            {!sessions.length ? (
              <PageEmpty icon="✂️" title="Chưa cắt video nào" compact>
                Dán link bên trái, chọn ✨ AI phân tích hoặc ✂️ Tự cắt rồi bấm nút — video hiện ở đây để xem và chọn đoạn cắt.
              </PageEmpty>
            ) : sessions.map((s) => (
              <SessionCard key={s.id} s={s} picked={picked} onPick={pickParts} focused={s.id === focusSession || (!focusSession && s.run_id === focusRun)}
                           cardRef={(el) => { cardRefs.current[s.id] = el; }} onChanged={refresh}
                           prompts={prompts} onPrompts={setPrompts} langs={status.title_langs ?? DEFAULT_LANGS} promptMax={status.prompt_max}
                           canHear={status.whisper}
                           onEdit={(part, only) => openEditor(part, s, only)}
                           onDub={(boardIds) => navigate(`/tools/dub?clips=${boardIds.join(",")}`)} />
            ))}
          </div>
        </div>
      </div>
    </>
  );
}

function SessionCard({ s, picked, onPick, focused, cardRef, onChanged, onEdit, onDub, prompts, onPrompts, langs, promptMax, canHear }: {
  /** the videos ticked on the page (editing job ids) — shared by every card, so a pick can span several */
  picked: Set<string>;
  onPick: (jobIds: string[], on: boolean) => void;
  /** this machine can hear the words (Whisper) */
  canHear: boolean;
  prompts: CutPrompt[];
  onPrompts: (list: CutPrompt[]) => void;
  langs: string[];
  promptMax: number;
  s: CutSession;
  focused: boolean;
  cardRef: (el: HTMLElement | null) => void;
  onChanged: () => void;
  onEdit: (part: CutPartView, only?: string[]) => void;
  onDub: (boardIds: number[]) => void;
}) {
  const [editingRows, setEditingRows] = useState(false);
  const busy = isBusy(s);
  const parts = s.parts;
  // "✂️ Cắt luôn": the parts are typed / pasted from the start — also while the video downloads
  const quick = !!s.quick;
  const showRows = s.status === "review" || editingRows || (quick && !parts.length && s.status !== "done" && s.status !== "cutting");
  const pickedParts = parts.filter((p) => picked.has(p.job_id));
  const toggle = (p: CutPartView) => onPick([p.job_id], !picked.has(p.job_id));
  const allPicked = parts.length > 0 && pickedParts.length === parts.length;
  const planning = s.status === "review" && !s.rows.length && !parts.length;
  const hearing = isHearing(s);
  const howLabel = quick ? (planning ? "tự cắt — đã tải xong, chờ nhập đoạn" : "tự cắt")
    : planning ? "đã tải xong — chờ chọn đoạn" : !s.prepared && s.ask ? "" : s.how === "prompt" ? `theo yêu cầu “${s.prompt.slice(0, 60)}${s.prompt.length > 60 ? "…" : ""}”`
    : s.how === "manual" ? "tự cắt" : s.how === "even" ? "chia đều" : "AI tự chọn";

  async function act(fn: () => Promise<unknown>, ok?: string) {
    try { await fn(); if (ok) toast.success(ok); } catch (e) { toast.error(errMessage(e)); } finally { onChanged(); }
  }
  async function remove() {
    if (!await askConfirm(`Xoá “${sessionName(s)}” khỏi danh sách? ${parts.length ? `${parts.length} video đã cắt vẫn còn trong Clip của tôi.` : ""}`, { ok: "Xoá", danger: true })) return;
    await act(() => deleteCutSessions([s.id]));
  }

  return (
    <section ref={cardRef} className={`qt-card ct-s${focused ? " is-focus" : ""}`}>
      <div className="ct-s__head">
        <div className="ct-s__title">
          <strong title={s.url ?? s.title}>{sessionName(s)}</strong>
          <small>
            {[s.url ? hostOf(s.url) : "file tải lên", s.duration_s ? fmtClock(s.duration_s) : "", langLabel(s.language),
              s.prepared ? (s.lines ? `${s.lines} câu${s.words === "captions" ? " từ phụ đề YouTube" : ""}` : s.heard ? "không có lời" : hearing ? "đang nghe lời" : "chưa nghe lời") : "", howLabel,
              s.how === "prompt" || s.how === "manual" ? "" : s.min_s === s.max_s ? `mỗi đoạn ${String(Math.round(s.min_s / 6) / 10).replace(".", ",")} phút` : `${s.min_s}–${s.max_s} giây`].filter(Boolean).join(" · ")}
          </small>
        </div>
        <div className="ct-s__acts">
          {busy && <StopButton stopping={s.stopping} onStop={() => stopCut(s.id).then(onChanged, (e) => { toast.error(errMessage(e)); throw e; })} />}
          {s.status === "error" && <button type="button" className="qt-btn qt-btn--small" onClick={() => void act(() => cutAgain(s.id), "Đã đưa vào hàng cắt lại.")}>↻ Làm lại</button>}
          {s.status === "done" && !editingRows && <button type="button" className="qt-btn qt-btn--small" onClick={() => setEditingRows(true)}>✂️ Sửa chỗ cắt</button>}
          {!busy && <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" title="Xoá khỏi danh sách (clip vẫn còn)" onClick={() => void remove()}>🗑</button>}
        </div>
      </div>
      {busy && (
        <div className="ct-s__progress">
          <div className="qt-dub__bar"><span style={{ width: `${s.status === "queued" ? 0 : s.progress}%` }} /></div>
          <span>{s.stopping ? "Đang dừng…" : `${s.phase}${s.status !== "queued" ? ` · ${s.progress}%` : ""}`}</span>
        </div>
      )}
      {s.status === "error" && s.error && <p className="ct__err">⚠ {s.error} <FreeUpButton message={s.error} /></p>}
      {s.prepared && !busy && hearing && (
        <div className="ct-hear" role="status">
          <span className="ct-hear__dot" aria-hidden="true" />
          <div className="ct-hear__body">
            <strong>🎧 Đang nghe lời trong video{s.hear === "run" ? ` · ${s.hear_progress ?? 0}%` : " · chờ video trước nghe xong"}</strong>
            <small>{s.heard ? "Không cần chờ: trong lúc này tool vẫn dùng phụ đề có sẵn, nghe xong sẽ tự thay bằng lời AI nghe được."
              : quick ? "Không cần chờ: nhập đoạn rồi bấm ✂️ Cắt được ngay — các video cắt ra tự có lời khi nghe xong (bật phụ đề trong ✏️ Chỉnh)."
              : "Không cần chờ: tự nhập đoạn rồi bấm ✂️ Cắt được ngay. Nghe xong thì “AI chọn đoạn” và phụ đề mới dùng được."}</small>
            <div className="qt-dub__bar"><span style={{ width: `${s.hear === "run" ? s.hear_progress ?? 0 : 0}%` }} /></div>
          </div>
          <StopButton label="Bỏ nghe lời" className="qt-btn qt-btn--small qt-btn--ghost" title={s.heard ? "Dừng nghe — giữ phụ đề có sẵn của YouTube" : "Dừng nghe lời — video vẫn cắt tay được; không có AI chọn đoạn và phụ đề"}
                      onStop={() => hearCut(s.id, false).then(onChanged, (e) => { toast.error(errMessage(e)); throw e; })} />
        </div>
      )}
      {s.prepared && !busy && !hearing && s.words === "captions" && canHear && (
        <p className="ct-hear ct-hear--idle">
          <span>{s.hear === "error" ? `⚠ Nghe lại bị lỗi: ${s.hear_error || "không rõ"} — vẫn đang dùng phụ đề có sẵn.`
            : "📝 Lời lấy từ phụ đề có sẵn của YouTube. Thấy chữ sai nhiều thì để AI nghe lại."}</span>
          <button type="button" className="qt-btn qt-btn--small" onClick={() => void act(() => hearCut(s.id, true, true), "AI đang nghe lại ở phía sau — bạn cứ làm tiếp.")}>
            🎧 Nghe lại
          </button>
        </p>
      )}
      {s.prepared && !busy && !hearing && !s.heard && canHear && (
        <p className="ct-hear ct-hear--idle">
          <span>{s.hear === "error" ? `⚠ Nghe lời lỗi: ${s.hear_error || "không rõ"}`
            : quick ? "Video này chưa được nghe lời — các video cắt ra sẽ chưa có lời để làm phụ đề."
            : "Video này chưa được nghe lời — cần cho “AI chọn đoạn” và phụ đề (cắt tay thì không cần)."}</span>
          <button type="button" className="qt-btn qt-btn--small" onClick={() => void act(() => hearCut(s.id, true), "Đang nghe lời ở phía sau — bạn cứ làm tiếp.")}>
            🎧 {s.hear === "error" ? "Nghe lại" : "Nghe lời"}
          </button>
        </p>
      )}
      {s.note && !busy && !showRows && <p className="ct-s__note">💡 {s.note}</p>}
      {s.name && !busy && !showRows && (
        <p className="ct-s__name">
          <span>🏷 Tiêu đề video: <strong>{s.name}</strong></span>
          <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" onClick={() => copyText(s.name ?? "", "Đã copy tiêu đề video.")}>📋 Copy</button>
          {parts.length > 0 && (
            <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" title="Name | start_1 | end_1 | title_bottom_1 | … — một dòng, dán sang công cụ dựng clip khác"
                    onClick={() => copyText(pipeText(s.name ?? "", parts), "Đã copy Name + mốc giờ + tiêu đề từng đoạn.")}>📋 Copy cả tiêu đề các đoạn</button>
          )}
        </p>
      )}
      {showRows && (s.prepared || quick) && (
        <RowsEditor s={s} prompts={prompts} onPrompts={onPrompts} langs={langs} promptMax={promptMax} onChanged={onChanged} initial={s.status === "done" && s.parts.length ? s.parts.map((p) => ({ start: p.start, end: p.end, title: p.title, ...(p.subtitle ? { subtitle: p.subtitle } : {}) })) : s.rows}
                    onCancel={s.status === "done" ? () => setEditingRows(false) : undefined}
                    onDone={() => { setEditingRows(false); onChanged(); }} />
      )}
      {parts.length > 0 && !showRows && (
        <>
          <div className="ct-s__bar">
            <label className="qt-check"><input type="checkbox" checked={allPicked}
              onChange={() => onPick(parts.map((p) => p.job_id), !allPicked)} /> Chọn tất cả ({parts.length})</label>
            {pickedParts.length > 0 && (
              <>
                <button type="button" className="qt-btn qt-btn--small qt-btn--accent"
                        onClick={() => onEdit(pickedParts[0], pickedParts.map((p) => p.job_id))}>✏️ Chỉnh {pickedParts.length} video</button>
                <button type="button" className="qt-btn qt-btn--small" disabled={!pickedParts.some((p) => p.board_id)}
                        onClick={() => onDub(pickedParts.filter((p) => p.board_id).map((p) => p.board_id!).slice(0, 10))}
                        title="Mở trang Lồng tiếng với các video này (tối đa 10 một lần)">🎙 Lồng tiếng {Math.min(10, pickedParts.length)}</button>
                <ZipSaveButton className="qt-btn qt-btn--small" ids={pickedParts.filter((p) => p.board_id).map((p) => p.board_id!)}
                               label={`⬇ Tải ${pickedParts.length} (.zip)`} />
              </>
            )}
            {!pickedParts.length && parts.length > 1 && (
              <button type="button" className="qt-btn qt-btn--small" onClick={() => onEdit(parts[0])}>✏️ Chỉnh cả loạt</button>
            )}
          </div>
          <div className="ct-parts">
            {parts.map((p) => (
              <PartCard key={p.index} p={p} picked={picked.has(p.job_id)} onPick={() => toggle(p)}
                        onEdit={() => onEdit(p)} onDub={() => p.board_id && onDub([p.board_id])} />
            ))}
          </div>
        </>
      )}
    </section>
  );
}

function PartCard({ p, picked, onPick, onEdit, onDub }: {
  p: CutPartView; picked: boolean; onPick: () => void; onEdit: () => void; onDub: () => void;
}) {
  const navigate = useNavigate();
  const working = !!p.status && WORKING.includes(p.status);
  const missing = p.status === "missing";
  const dur = p.duration_s ?? p.end - p.start;
  const name = p.name || p.title;
  return (
    <div className={`ct-part${picked ? " is-picked" : ""}`}>
      <button type="button" className="ct-part__thumb" onClick={onEdit} disabled={missing} title="Mở trình chỉnh sửa">
        <img src={`/api/media/${p.media_id}/poster`} alt="" loading="lazy" onError={(e) => { (e.target as HTMLImageElement).style.visibility = "hidden"; }} />
        <span className="ct-part__dur">{fmtClock(dur)}</span>
        {working && <span className="ct-part__busy">⏳ {p.status === "queued" ? "chờ" : `${p.progress ?? 0}%`}</span>}
        {p.status === "error" && <span className="ct-part__busy is-err" title={p.error ?? ""}>⚠ lỗi</span>}
      </button>
      <label className="ct-part__pick" title="Chọn video này"><input type="checkbox" checked={picked} onChange={onPick} /></label>
      <div className="ct-part__body">
        {p.board_id ? (
          <button type="button" className="ct-part__name" title={`${name} — mở clip (đăng, lên lịch, viết bài)`} onClick={() => navigate(`/clips/${p.board_id}/export`)}>
            {p.index}. {name}
          </button>
        ) : <strong title={name}>{p.index}. {name}</strong>}
        {p.subtitle && <em className="ct-part__sub" title={p.subtitle}>{p.subtitle}</em>}
        <small>
          {fmtClock(p.start)}–{fmtClock(p.end)} · {p.edited ? "✓ đã chỉnh" : "chưa chỉnh"}
          {p.sub_lang && p.sub_lang !== "none" ? ` · phụ đề ${subLangName(p.sub_lang)}` : ""}
        </small>
      </div>
      <div className="ct-part__acts">
        <button type="button" className="qt-btn qt-btn--small qt-btn--accent" disabled={missing} onClick={onEdit}>✏️ Chỉnh</button>
        <SaveButton className="qt-btn qt-btn--small" label="⬇" title="Lưu video này vào thư mục lưu video"
                    ids={p.board_id ? [p.board_id] : []}
                    media={p.board_id ? [] : [{ media_id: p.media_id, name }]} />
        <button type="button" className="qt-btn qt-btn--small" disabled={!p.board_id} onClick={onDub} title="Lồng tiếng video này" aria-label={`Lồng tiếng ${name}`}>🎙</button>
      </div>
    </div>
  );
}

/**
 * The parts of one video before cutting: the source to watch, the parts (▦ Bảng ⇄ ✍️ Văn bản, one list) and ✂️ Cắt.
 * A video sent to "✨ AI phân tích" comes with the AI's parts; "✨ Gợi ý lại" (folded) asks again another way. A
 * "✂️ Tự cắt" video has no AI: the parts are typed / pasted — also while it downloads. Shown again for "✂️ Sửa chỗ cắt".
 */
function RowsEditor({ s, initial, onCancel, onDone, prompts, onPrompts, langs, promptMax, onChanged }: {
  s: CutSession; initial: DubCutRow[]; onCancel?: () => void; onDone: () => void;
  prompts: CutPrompt[]; onPrompts: (list: CutPrompt[]) => void; langs: string[]; promptMax: number; onChanged: () => void;
}) {
  // "✂️ Tự cắt": no AI here, and the parts can be typed while the video still downloads
  const quick = !!s.quick;
  const [rows, setRowsState] = useState<PlanRow[]>(() => (initial.length ? rowsFrom(initial) : [newRow(0)]));
  // rows the seller changed are never replaced by a poll; rows straight from the agent follow it
  const touched = useRef(false);
  const adopted = useRef(JSON.stringify(initial));
  const setRows = (next: PlanRow[]) => { touched.current = true; setRowsState(next); };
  const [fromAi, setFromAi] = useState(initial.length > 0 && s.by !== "manual");
  const [tried, setTried] = useState(false);
  // the AI's choice: the one this video was picked with, or (nothing picked yet) the one used last time
  const [ai, setAi] = useState<AiPick>(() => {
    if (!s.prompt && (s.how === "manual" || !initial.length)) return loadAiPick(prompts);
    const custom = s.min_s === s.max_s;
    return { how: s.how === "prompt" || s.how === "even" ? s.how : "ai", prompt: s.prompt,
             promptId: prompts.find((p) => p.text.trim() === s.prompt.trim())?.id ?? "", titleLang: s.title_lang ?? "",
             lenKey: custom ? CUSTOM : LENGTHS.find((l) => l.min === s.min_s && l.max === s.max_s)?.key ?? "30-60",
             customMin: String(custom ? cleanMin(s.min_s / 60) : 2), maxParts: s.max_parts };
  });
  const [name, setName] = useState(s.name ?? "");
  const [busy, setBusy] = useState<"" | "suggest" | "cut">("");
  // the "✍️ Văn bản" tab has a line that does not read: nothing is cut until it does
  const [textState, setTextState] = useState<TextState>("");
  const textBad = textState !== "";
  const [note, setNote] = useState(s.note);
  // "Tốc độ" and "Sáng / tối": previewed on the source right here, put on every part when cut (and exported so)
  const [rate, setRate] = useState(() => normSpeed(s.speed ?? 1));
  const [vol, setVol] = useState(() => normVolume(s.volume ?? 1));
  const [bright, setBright] = useState(() => normAdjust(s.adjust ?? null)?.brightness ?? 1);
  const outChanged = rate !== 1 || vol !== 1 || Math.abs(bright - 1) >= 0.005;
  const hearing = isHearing(s);
  const video = useRef<HTMLVideoElement>(null);
  useEffect(() => { if (video.current) video.current.playbackRate = rate; }, [rate]);
  useEffect(() => { setGain(video.current, vol); }, [vol]);  // above 100 % goes through Web Audio
  const stopAt = useRef<number | null>(null);
  const dur = s.duration_s;
  const plan = planParts(rows, dur);
  const total = plan.parts.reduce((n, p) => n + (p.end - p.start), 0);
  // nothing picked yet: the AI panel opens by itself
  const noParts = !rows.some((r) => r.title.trim() || r.end !== null);

  // the prompts arrive after the page opens: the one used last time goes into an empty request
  useEffect(() => {
    if (!ai.prompt && prompts.length) setAi((cur) => (cur.prompt ? cur : { ...cur, ...(({ prompt, promptId }) => ({ prompt, promptId }))(loadAiPick(prompts)) }));
  }, [prompts.length]); // eslint-disable-line react-hooks/exhaustive-deps
  // the AI's parts arrived (the analysis finished while the card was open): show them, unless the seller typed here
  useEffect(() => {
    const key = JSON.stringify(initial);
    if (key === adopted.current) return;
    adopted.current = key;
    if (!touched.current && initial.length) { setRowsState(rowsFrom(initial)); setFromAi(s.by !== "manual"); setNote(s.note); setName(s.name ?? ""); }
  }, [initial]); // eslint-disable-line react-hooks/exhaustive-deps

  function play(a: number, b: number) {
    const v = video.current;
    if (!v) return;
    v.currentTime = a;
    stopAt.current = b;
    void v.play().catch(() => undefined);
  }

  /** The AI (or an even split) fills the parts again, another way. */
  async function suggest() {
    if (ai.how === "prompt" && !ai.prompt.trim()) { toast.warning("Gõ yêu cầu cắt trước (hoặc chọn một prompt đã lưu)."); return; }
    if (touched.current && !noParts && !await askConfirm("Các đoạn đang có sẽ được thay bằng gợi ý mới. Tiếp tục?")) return;
    saveAiPick(ai);
    setBusy("suggest");
    try {
      const r = await suggestCut(s.id, aiRequest(ai));
      touched.current = false;
      adopted.current = JSON.stringify(r.rows);
      setRowsState(rowsFrom(r.rows));
      setFromAi(true);
      setTried(false);
      setNote(r.note);
      setName(r.name ?? "");
      toast.success(`${r.by === "ai" ? "AI gợi ý" : "Chia được"} ${r.rows.length} đoạn — xem lại, sửa nếu cần rồi bấm Cắt.`);
    } catch (e) {
      toast.error(errMessage(e));
    } finally {
      setBusy("");
      onChanged();
    }
  }
  // the download failed for good (the card above says why and has ↻ Làm lại): never keep saying "đang tải"
  const loadFailed = !s.prepared && s.status === "error";
  async function cut() {
    if (textBad) { toast.warning(textState === "empty" ? "Chưa có đoạn nào — dán / gõ các đoạn ở tab Văn bản." : "Tab Văn bản chưa đúng định dạng — bấm ✨ AI viết lại hoặc sửa tay rồi mới cắt được."); return; }
    if (!s.prepared) { toast.info(loadFailed ? "Không tải được video — bấm ↻ Làm lại ở đầu thẻ." : "Video đang tải về — tải xong là bấm Cắt được."); return; }
    setTried(true);
    if (plan.problems.length) {
      toast.warning(plan.problems.slice(0, 3).join(" · ") + (plan.problems.length > 3 ? ` · và ${plan.problems.length - 3} lỗi khác` : ""));
      return;
    }
    if (s.parts.length && !await askConfirm(`Cắt lại sẽ thay video của ${s.parts.length} phần đã cắt (phần đã chỉnh giữ kiểu chỉnh, cần xuất lại). Tiếp tục?`)) return;
    setBusy("cut");
    try {
      // the slider was moved (or moved back): every part gets it; untouched → nothing is sent
      const adjust = normAdjust({ brightness: bright, contrast: 1, saturation: 1 });
      const hadAdjust = !!normAdjust(s.adjust ?? null);
      await cutNow(s.id, plan.parts, fromAi ? undefined : "manual", adjust ?? (hadAdjust ? {} : undefined),
                   rate !== 1 || (s.speed ?? 1) !== 1 ? rate : undefined, vol !== 1 || (s.volume ?? 1) !== 1 ? vol : undefined);
      announceRunning();
      toast.success(`Đang cắt ${plan.parts.length} video…`);
      onDone();
    } catch (e) {
      toast.error(errMessage(e));
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="ct-rows">
      <div className="ct-rows__top">
        {s.source_url ? (
          <video ref={video} className="ct-rows__video" src={s.source_url} controls playsInline preload="metadata"
                 style={Math.abs(bright - 1) >= 0.005 ? { filter: `brightness(${bright})` } : undefined}
                 onLoadedMetadata={(e) => { e.currentTarget.playbackRate = rate; setGain(e.currentTarget, vol); }}
                 onPlay={(e) => { e.currentTarget.playbackRate = rate; setGain(e.currentTarget, vol); }}
                 onTimeUpdate={(e) => { const t = e.currentTarget.currentTime; if (stopAt.current !== null && t >= stopAt.current) { e.currentTarget.pause(); stopAt.current = null; } }} />
        ) : (
          loadFailed
            ? <div className="ct-rows__video ct-rows__novideo is-err" role="status">⚠ Không tải được video — bấm ↻ Làm lại</div>
            : <div className="ct-rows__video ct-rows__novideo" role="status">⏳ Video đang tải về…</div>
        )}
        <div className="ct-rows__side">
          {quick && (
            <p className="ct-rows__tip">Gõ các đoạn ở tab <b>✍️ Văn bản</b> (gõ tự do cũng được — bấm <b>✨ AI viết lại</b> cho đúng định dạng) hoặc ở tab <b>▦ Bảng</b>.
              Tool cắt đúng y các đoạn bạn gõ.{s.prepared ? "" : " Nhập được ngay, tải xong là bấm Cắt."}</p>
          )}
          {!quick && note && <p className="ct-s__note">💡 {note}</p>}
          {!quick && name && (
            <p className="ct-s__name">
              <span>🏷 Tiêu đề video: <strong>{name}</strong></span>
              <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" disabled={!plan.parts.length}
                      onClick={() => copyText(pipeText(name, plan.parts), "Đã copy Name + mốc giờ + tiêu đề từng đoạn.")}>📋 Copy</button>
            </p>
          )}
          {!quick && (
            <details className="ct-fold ct-fold--ai" open={noParts || undefined}>
              <summary>{fromAi ? "✨ Gợi ý lại" : "✨ Để AI chọn đoạn"} <small>{aiLabel(ai, prompts)}</small></summary>
              {hearing && !s.heard && ai.how !== "even" && <small className="qt-card__hint">Tool đang nghe lời ({s.hear_progress ?? 0}%) — AI chọn được khi nghe xong.</small>}
              <AiPickFields value={ai} onChange={setAi} prompts={prompts} onPrompts={onPrompts} langs={langs} promptMax={promptMax} duration={dur} compact />
              <button type="button" className="qt-btn qt-btn--small ct-fold__go" disabled={!!busy || (hearing && !s.heard && ai.how !== "even")} onClick={() => void suggest()}>
                {busy === "suggest" ? "AI đang chọn…" : hearing && !s.heard && ai.how !== "even" ? `⏳ Chờ nghe lời ${s.hear_progress ?? 0}%` : ai.how === "even" ? "⇔ Chia lại" : fromAi ? "✨ Gợi ý lại" : "✨ AI chọn đoạn"}
              </button>
            </details>
          )}
          {/* speed / volume / brightness for every part: folded (the editor has them too) */}
          <details className="ct-fold" open={outChanged || undefined}>
            <summary>Tốc độ · âm lượng · sáng tối
              <small>{outChanged ? [rate !== 1 ? speedLabel(rate) : "", vol !== 1 ? `âm lượng ${volumeLabel(vol)}` : "", Math.abs(bright - 1) >= 0.005 ? `sáng ${Math.round(bright * 100)}%` : ""].filter(Boolean).join(" · ") : "như gốc"}</small>
            </summary>
            <label className="ct-rows__bright" title="Mọi đoạn cắt ra được XUẤT đúng tốc độ này (hình và tiếng cùng đổi); sửa tiếp được trong ✏️ Chỉnh">
              <span>Tốc độ <small>{speedLabel(rate)}</small></span>
              <TickRange min={SPEED_MIN} max={SPEED_MAX} step={0.1} value={rate} every={0.1} marks={SPEED_MARKS} disabled={!!busy} onChange={(v) => setRate(normSpeed(v))} ariaLabel="Tốc độ video" />
            </label>
            <label className="ct-rows__bright" title="Mọi đoạn cắt ra được XUẤT to / nhỏ đúng mức này (0 = tắt tiếng, 100% = như gốc)">
              <span>Âm lượng <small>{volumeLabel(vol)}</small></span>
              <TickRange min={0} max={VOLUME_MAX} step={0.05} value={vol} every={0.1} marks={VOLUME_MARKS} disabled={!!busy} onChange={(v) => setVol(normVolume(v))} ariaLabel="Âm lượng" />
            </label>
            <label className="ct-rows__bright" title="Mọi đoạn cắt ra đều theo mức sáng này (sửa tiếp được trong ✏️ Chỉnh → Khung nền)">
              <span>Sáng / tối <small>{Math.round(bright * 100)}%</small></span>
              <TickRange min={0.4} max={1.8} step={0.01} value={bright} every={0.1} marks={[1]} disabled={!!busy} onChange={setBright} ariaLabel="Sáng tối" />
            </label>
          </details>
        </div>
      </div>
      <PartsEditor rows={rows} onRows={setRows} duration={dur} disabled={!!busy} showAll={tried} defaultView={quick ? "text" : "table"} onTextState={setTextState}
                   now={s.source_url ? () => video.current?.currentTime ?? null : undefined} onPlay={s.source_url ? play : undefined} />
      <div className="ct-rows__foot">
        <span className="ct-rows__sum" role="status">
          {textState === "empty" ? "Chưa có đoạn nào — dán danh sách hoặc gõ ở tab Bảng" : textBad ? "Tab Văn bản chưa đúng định dạng — bấm ✨ AI viết lại hoặc sửa tay rồi mới cắt được"
            : plan.parts.length ? `${plan.parts.length} đoạn · tổng ${clockText(total)}${dur ? ` / video ${clockText(dur)}` : ""}` : dur ? `Video dài ${clockText(dur)}` : ""}
        </span>
        <span className="ct-rows__sp" />
        {onCancel && <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" disabled={!!busy} onClick={onCancel}>Huỷ</button>}
        <button type="button" className="qt-btn qt-btn--accent" disabled={!!busy || textBad || !s.prepared} onClick={() => void cut()}
                title={textState === "empty" ? "Chưa có đoạn nào" : textBad ? "Sửa các dòng sai ở tab Văn bản trước" : loadFailed ? "Video chưa tải được — bấm ↻ Làm lại ở đầu thẻ" : !s.prepared ? "Chờ video tải xong" : undefined}>
          {busy === "cut" ? "Đang gửi…" : loadFailed ? "⚠ Chưa tải được video" : !s.prepared ? "⏳ Đang tải video…" : `✂️ Cắt ${Math.max(1, plan.parts.length)} đoạn`}
        </button>
      </div>
    </div>
  );
}
