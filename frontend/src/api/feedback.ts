import { apiClient } from './client'
import type { Feedback, Prediction } from './types'

export async function fetchFeedback(params: { upload_id?: string; limit?: number; offset?: number }) {
  const res = await apiClient.get<Feedback[]>('/feedback', { params })
  return res.data
}

export async function fetchFeedbackById(feedbackId: string) {
  const res = await apiClient.get<Feedback>(`/feedback/${feedbackId}`)
  return res.data
}

export async function rerunFeedback(feedbackId: string) {
  const res = await apiClient.post<Prediction>(`/feedback/${feedbackId}/rerun`)
  return res.data
}

export async function reclassifyWithGpt(feedbackId: string) {
  const res = await apiClient.post<Prediction>(`/feedback/${feedbackId}/rerun`, null, {
    params: { force_gpt: true },
  })
  return res.data
}

export async function confirmPrediction(feedbackId: string) {
  const res = await apiClient.post<Prediction>(`/feedback/${feedbackId}/confirm`)
  return res.data
}

export function exportFeedbackCsvUrl(uploadId?: string) {
  const base = `${apiClient.defaults.baseURL}/exports/feedback.csv`
  return uploadId ? `${base}?upload_id=${uploadId}` : base
}
