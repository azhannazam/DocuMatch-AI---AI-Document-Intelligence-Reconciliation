export function BrandMark({ className = "size-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden className={className}>
      <rect width="32" height="32" rx="6" className="fill-accent" />
      <path
        d="M8 9h11M8 14h11M13 19h11M13 24h11"
        className="stroke-white"
        strokeWidth="2.6"
        strokeLinecap="square"
      />
    </svg>
  );
}

export function Brand() {
  return (
    <span className="flex items-center gap-2.5 text-lg font-semibold">
      <BrandMark />
      DocuMatch
    </span>
  );
}
