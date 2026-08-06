import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Button } from '@/components/ui/Button'
import { submitSingleFeedback } from '@/api/uploads'
import { confirmPrediction, reclassifyWithGpt, rerunFeedback } from '@/api/feedback'
import { apiErrorMessage } from '@/api/client'
import { PredictionSummary } from '@/features/feedback/PredictionSummary'
import type { Prediction } from '@/api/types'

export function SingleFeedbackForm() {
  const [text, setText] = useState('')
  const [feedbackId, setFeedbackId] = useState<string | null>(null)
  const [result, setResult] = useState<Prediction | null>(null)
  const queryClient = useQueryClient()

  const invalidateAfterAction = () => {
    queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    queryClient.invalidateQueries({ queryKey: ['feedback-list'] })
  }

  const mutation = useMutation({
    mutationFn: submitSingleFeedback,
    onSuccess: (data) => {
      toast.success('Feedback analyzed.')
      setText('')
      setFeedbackId(data.feedback.id)
      setResult(data.prediction)
      invalidateAfterAction()
    },
    onError: (err) => toast.error(apiErrorMessage(err, 'Could not analyze feedback.')),
  })

  const rerun = useMutation({
    mutationFn: () => rerunFeedback(feedbackId as string),
    onSuccess: (data) => {
      toast.success('Re-analyzed with the latest prompt version.')
      setResult(data)
      invalidateAfterAction()
    },
    onError: () => toast.error('Re-run failed. Please try again.'),
  })

  const confirm = useMutation({
    mutationFn: () => confirmPrediction(feedbackId as string),
    onSuccess: (data) => {
      toast.success('Marked as reviewed — no GPT call made.')
      setResult(data)
      invalidateAfterAction()
    },
    onError: () => toast.error('Could not confirm. Please try again.'),
  })

  const askGpt = useMutation({
    mutationFn: () => reclassifyWithGpt(feedbackId as string),
    onSuccess: (data) => {
      toast.success('Re-classified with GPT.')
      setResult(data)
      invalidateAfterAction()
    },
    onError: () => toast.error('GPT re-classification failed. Please try again.'),
  })

  return (
    <div className="space-y-5">
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (!text.trim()) return
          setResult(null)
          setFeedbackId(null)
          mutation.mutate(text.trim())
        }}
        className="space-y-3"
      >
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Paste one piece of feedback…"
          rows={5}
          className="w-full resize-none rounded-xl border border-[var(--color-border)] bg-transparent p-3 text-sm outline-none focus:border-blue-500"
        />
        <div className="flex justify-end">
          <Button type="submit" disabled={mutation.isPending || !text.trim()}>
            {mutation.isPending ? 'Analyzing…' : 'Analyze →'}
          </Button>
        </div>
      </form>

      {result && (
        <div className="space-y-3 border-t border-[var(--color-border)] pt-5">
          <PredictionSummary prediction={result} />

          {result.needs_human_review ? (
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" size="sm" onClick={() => confirm.mutate()} disabled={confirm.isPending || askGpt.isPending}>
                {confirm.isPending ? 'Confirming…' : '✓ Trust it'}
              </Button>
              <Button variant="secondary" size="sm" onClick={() => askGpt.mutate()} disabled={confirm.isPending || askGpt.isPending}>
                {askGpt.isPending ? 'Asking GPT…' : 'Ask GPT instead'}
              </Button>
            </div>
          ) : (
            <Button variant="secondary" size="sm" onClick={() => rerun.mutate()} disabled={rerun.isPending}>
              {rerun.isPending ? 'Re-analyzing…' : '↻ Re-run AI analysis'}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
