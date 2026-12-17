import { useEffect, useState } from "react";

/** How long a start-up may take before the screen suggests the agent is down. */
const SLOW_AFTER_MS = 6000;

function Brand() {
  return (
    <div className="app-loading__brand">
      <img className="app-loading__logo app-loading__logo--img" src="/dflow-logo.png" alt="" aria-hidden="true" />
      <span className="app-loading__name dflow-wordmark" aria-label="DFlow"><span className="dflow-wordmark__d">D</span>FLOW</span>
    </div>
  );
}

/** Start-up when the cloud database does not answer: the reason, and that nothing is lost. The app retries by itself. */
export function DataDown({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="app-loading" role="alert">
      <Brand />
      <p className="app-loading__text">Chưa mở được dữ liệu</p>
      <div className="app-loading__slow">
        <p>{message}</p>
        <p>DFlow tự thử lại sau mỗi 20 giây.</p>
        <button type="button" className="app-loading__btn" onClick={onRetry}>Thử lại ngay</button>
      </div>
    </div>
  );
}

/**
 * Full-screen start-up state while the first board list loads. Past a few
 * seconds it says what to do instead of leaving a bare "Loading…" forever.
 */
export function AppLoading() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    return () => clearTimeout(t);
  }, []);

  return (
    <div className="app-loading" role="status" aria-live="polite">
      <Brand />
      <div className="app-loading__spinner" aria-hidden="true" />
      <p className="app-loading__text">Đang khởi động…</p>
      {slow && (
        <div className="app-loading__slow">
          <p>
            Lâu hơn bình thường — DFlow đang chờ máy chủ dữ liệu. Kiểm tra mạng rồi bấm Tải lại; vẫn vậy thì Thoát DFlow
            ở biểu tượng cạnh đồng hồ và mở lại.
          </p>
          <button type="button" className="app-loading__btn" onClick={() => window.location.reload()}>
            Tải lại
          </button>
        </div>
      )}
    </div>
  );
}
