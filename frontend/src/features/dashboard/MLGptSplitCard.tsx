import { ChartCard } from '@/components/charts/ChartCard'
import { ChartSkeleton } from '@/components/ui/Skeleton'
import { EmptyState } from '@/components/ui/EmptyState'
import type { DashboardData } from '@/api/types'

function LegendItem({ color, label, count, pct }: { color: string; label: string; count: number; pct: number }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs">
      <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
      <span className="text-[var(--color-ink-secondary)]">{label}</span>
      <span className="font-medium tabular-nums text-[var(--color-ink)]">
        {count} ({pct}%)
      </span>
    </span>
  )
}

export function MLGptSplitCard({ data, isLoading }: { data?: DashboardData; isLoading: boolean }) {
  // Dashboard snapshots are a precomputed cache (see dashboard_service.py); a snapshot
  // generated before this card's ml_vs_gpt field existed is served as-is, with the key
  // simply absent — never assume it's there just because `data` resolved.
  const mlVsGpt = data?.ml_vs_gpt

  if (isLoading) {
    return (
      <ChartCard title="ML vs GPT" subtitle="Knowledge distillation: how much the local model handled">
        <ChartSkeleton />
      </ChartCard>
    )
  }

  if (!mlVsGpt || mlVsGpt.total_predictions === 0) {
    return (
      <ChartCard title="ML vs GPT" subtitle="Knowledge distillation: how much the local model handled">
        <EmptyState icon="🤖" title="No predictions yet" />
      </ChartCard>
    )
  }

  // Status colors, not arbitrary categorical ones: "trusted" and "needs review" are
  // genuine confidence states (see README's two-tier gate), and GPT is the neutral
  // default path — not a status, just the other route — so it stays gray rather than
  // competing with the two ML states for visual weight.
  const segments = [
    { label: 'ML — trusted', count: mlVsGpt.ml_trusted, pct: mlVsGpt.ml_trusted_percentage, color: 'var(--color-positive)' },
    { label: 'ML — needs review', count: mlVsGpt.ml_needs_review, pct: mlVsGpt.ml_needs_review_percentage, color: 'var(--color-watch)' },
    // ink-muted, not color-neutral: validated via validate_palette.js — color-neutral
    // (#9ca3af) sat at 2.47:1 contrast against the light surface (fails the 3:1 floor);
    // ink-muted clears it in both themes while staying deliberately gray (see below).
    { label: 'GPT', count: mlVsGpt.gpt_handled, pct: mlVsGpt.gpt_percentage, color: 'var(--color-ink-muted)' },
  ].filter((s) => s.count > 0)

  return (
    <ChartCard
      title="ML vs GPT"
      subtitle="Knowledge distillation: how much the local model handled, and how much of that is trusted outright"
    >
      <div className="flex h-full flex-col justify-center gap-5">
        <div>
          <div className="text-3xl font-semibold text-[var(--color-ink)]">{mlVsGpt.ml_handled}</div>
          <div className="text-xs text-[var(--color-ink-muted)]">
            GPT call{mlVsGpt.ml_handled === 1 ? '' : 's'} avoided, out of {mlVsGpt.total_predictions} total predictions
          </div>
        </div>

        <div className="flex h-3 w-full overflow-hidden rounded-full bg-[var(--color-grid)]">
          {segments.map((s, i) => (
            <div
              key={s.label}
              title={`${s.label}: ${s.count} (${s.pct}%)`}
              className={`box-border h-full rounded-full ${i < segments.length - 1 ? 'border-r-2' : ''}`}
              style={{ width: `${s.pct}%`, backgroundColor: s.color, borderColor: 'var(--color-surface)' }}
            />
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          {segments.map((s) => (
            <LegendItem key={s.label} color={s.color} label={s.label} count={s.count} pct={s.pct} />
          ))}
        </div>

        <div className="text-xs text-[var(--color-ink-muted)]">
          Avg ML confidence:{' '}
          {mlVsGpt.avg_ml_confidence !== null ? `${(mlVsGpt.avg_ml_confidence * 100).toFixed(1)}%` : 'n/a'}
        </div>
      </div>
    </ChartCard>
  )
}
