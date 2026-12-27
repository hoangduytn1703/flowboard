import type { DubJob } from "../../../api/dub";
import { ProgressRing } from "../ProgressRing";

/**
 * One video being exported: its progress in the middle of the window, over the locked editor — it used to be only a
 * thin bar in the top corner. "Ẩn" puts it away (the top bar then shows the progress); leaving the page is fine too,
 * the export goes on.
 */
export function ExportCover({ job, sending, onStop, onHide }: {
  job: DubJob;
  /** the export was asked for, the agent has not answered yet */
  sending: boolean;
  onStop: () => Promise<unknown> | void;
  onHide: () => void;
}) {
  const waiting = sending || job.status === "queued";
  return (
    <div className="dx-export">
      <div className="dx-export__box">
        <ProgressRing percent={job.progress} waiting={waiting} title="Đang xuất video"
                      phase={job.stopping ? "Đang dừng…" : sending ? "Đang gửi…" : job.phase}
                      onStop={sending ? undefined : onStop} stopping={job.stopping} />
        <button type="button" className="qt-btn qt-btn--small qt-btn--ghost" onClick={onHide}>Ẩn khung này</button>
      </div>
    </div>
  );
}
