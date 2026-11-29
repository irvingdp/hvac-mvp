import type { ReactNode } from "react";

/** 「i」小圖示：滑鼠移過或鍵盤 focus 時顯示說明 */
export function InfoTip({ title, children, align = "left" }: { title?: string; children: ReactNode; align?: "left" | "right" }) {
  return (
    <span className={`infotip ${align}`} tabIndex={0} aria-label={title ?? "說明"}>
      <span className="infotip-icon" aria-hidden>i</span>
      <span className="infotip-body" role="tooltip">
        {title && <b>{title}</b>}
        {children}
      </span>
    </span>
  );
}
