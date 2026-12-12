/**
 * 静态角色占位（T6-1 / Demo-1 最小版）。
 *
 * 内联 SVG 画一个简单人形，固定尺寸、无动画、无表情切换、无素材管线；
 * 完整 AvatarRenderer（T6-1 正式版）留到 S3。属性只保留 size/className。
 */
export interface CharacterPlaceholderProps {
  /** 宽度（px），高度按 3:4 计算；默认 96×128。 */
  size?: number;
  className?: string;
}

export default function CharacterPlaceholder({
  size = 96,
  className = "",
}: CharacterPlaceholderProps) {
  const height = Math.round((size * 4) / 3);

  return (
    <div
      role="img"
      aria-label="聆心（占位立绘）"
      className={`select-none overflow-hidden rounded-2xl border border-night-700 bg-night-900/80 shadow-[0_0_24px_rgba(142,168,255,0.12)] ${className}`}
      style={{ width: size, height }}
    >
      <svg viewBox="0 0 96 128" width="100%" height="100%" aria-hidden="true" focusable="false">
        <defs>
          <radialGradient id="character-placeholder-bg" cx="50%" cy="35%" r="70%">
            <stop offset="0%" stopColor="#1f2940" />
            <stop offset="100%" stopColor="#0d1220" />
          </radialGradient>
        </defs>
        <rect x="0" y="0" width="96" height="128" fill="url(#character-placeholder-bg)" />
        {/* 头部与头发轮廓 */}
        <circle
          cx="48"
          cy="40"
          r="18"
          fill="#151c2e"
          stroke="#8ea8ff"
          strokeWidth="1.5"
          opacity="0.95"
        />
        <path
          d="M30 38c0-12 8-20 18-20s18 8 18 20"
          fill="none"
          stroke="#b6c6ff"
          strokeWidth="1.2"
          opacity="0.55"
        />
        {/* 肩膀/身体 */}
        <path
          d="M26 104c2-18 10-30 22-30s20 12 22 30"
          fill="#151c2e"
          stroke="#8ea8ff"
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
        {/* 领口与眼睛 */}
        <path
          d="M40 78c2 4 5 6 8 6s6-2 8-6"
          fill="none"
          stroke="#b6c6ff"
          strokeWidth="1.2"
          opacity="0.7"
        />
        <circle cx="41" cy="40" r="1.6" fill="#b6c6ff" />
        <circle cx="55" cy="40" r="1.6" fill="#b6c6ff" />
        <circle cx="48" cy="116" r="2" fill="#8ea8ff" opacity="0.8" />
      </svg>
    </div>
  );
}
