import { useId } from 'react';

export function SabayFlixLogoMark({ size = 14 }: { size?: number }) {
  const rawId = useId();
  const gradId = `sfGrad-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className="sf-logo-svg"
    >
      <defs>
        <linearGradient id={gradId} x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#00f0b5" />
          <stop offset="100%" stopColor="#00a3ff" />
        </linearGradient>
      </defs>
      <rect x="1.5" y="1.5" width="21" height="21" rx="6" fill={`url(#${gradId})`} />
      <path d="M9.2 7.4L17 12L9.2 16.6V7.4Z" fill="#06121a" />
    </svg>
  );
}

export function SabayFlixBadge({
  compact = false,
}: {
  compact?: boolean;
}) {
  return (
    <span
      className={`sf-badge${compact ? ' sf-badge--compact' : ''}`}
      title="SabayFlix"
    >
      <SabayFlixLogoMark size={compact ? 12 : 14} />
      <span>SabayFlix</span>
    </span>
  );
}
