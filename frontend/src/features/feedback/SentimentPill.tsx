import { SENTIMENT_COLORS } from '@/lib/constants'

// estimated=true marks an ML-sourced row's keyword-based guess (see
// heuristic_classifier.py) — never GPT-verified, so it's shown with reduced
// opacity, a dashed dot, and a tooltip rather than looking identical to a
// confirmed judgment.
export function SentimentPill({ sentiment, estimated = false }: { sentiment: string; estimated?: boolean }) {
  const color = SENTIMENT_COLORS[sentiment] ?? 'var(--color-neutral)'
  return (
    <span
      className={`inline-flex items-center gap-1.5 text-xs font-medium ${estimated ? 'opacity-70' : ''}`}
      title={estimated ? 'Keyword-based estimate — not GPT-verified' : undefined}
    >
      <span
        className={`h-2 w-2 rounded-full ${estimated ? 'border border-dashed' : ''}`}
        style={{ backgroundColor: estimated ? 'transparent' : color, borderColor: estimated ? color : undefined }}
      />
      {sentiment}
      {estimated && <span className="text-[var(--color-ink-muted)]">~</span>}
    </span>
  )
}
