import { useNavigate } from "react-router-dom";

/** The agent said this machine's disk is full (services/disk.py, services/error_report.py). */
export const isDiskFull = (message?: string | null): boolean => /ổ đĩa .*đã đầy/i.test(message ?? "");

/** Next to such an error: to "Clip của tôi", measured and heaviest first, where old videos are deleted. */
export function FreeUpButton({ message, className = "qt-btn qt-btn--small", onGo }: { message?: string | null; className?: string; onGo?: () => void }) {
  const navigate = useNavigate();
  if (!isDiskFull(message)) return null;
  return (
    <button type="button" className={className} onClick={() => { onGo?.(); navigate("/clips?scan=1"); }}>🗑 Xoá bớt video cũ</button>
  );
}
