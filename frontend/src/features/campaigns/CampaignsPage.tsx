import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { downloadFile } from '@/features/reports/download'
import { api } from '@/lib/api'
import type { CampaignDetail, CampaignSummary, Segment } from '@/lib/types'
import { useAuthStore } from '@/stores/auth'
import { previewMessage } from './message'

const when = (iso: string) => new Date(iso).toLocaleString('en-IN')
const SELECT = 'border-input h-9 w-full rounded-md border bg-white px-2 text-sm'

function NewCampaign({ onMade }: { onMade: (c: CampaignSummary) => void }) {
  const qc = useQueryClient()
  const segments = useQuery({ queryKey: ['segments'], queryFn: () => api<Segment[]>('/segments') })
  const [name, setName] = useState('')
  const [segment, setSegment] = useState('lapsed')
  const [message, setMessage] = useState(
    'Hi {name}, we have new arrivals in store. Come and have a look!',
  )
  const chosen = segments.data?.find((s) => s.id === segment)
  const reach = chosen?.with_consent ?? 0
  const create = useMutation({
    mutationFn: () =>
      api<CampaignSummary>('/campaigns', 'POST', {
        name: name.trim(),
        segment_id: segment,
        message: message.trim(),
      }),
    onSuccess: (c) => {
      setName('')
      void qc.invalidateQueries({ queryKey: ['campaigns'] })
      onMade(c)
    },
  })
  return (
    <div className="space-y-3 rounded-xl border border-ws-line bg-white p-4">
      <h2 className="font-semibold text-ws-ink">New campaign</h2>
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate()
        }}
      >
        <label className="block space-y-1.5">
          <span className="text-sm leading-none font-medium">Campaign name</span>
          <Input required minLength={2} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="block space-y-1.5">
          <span className="text-sm leading-none font-medium">Who to message</span>
          <select
            className={SELECT}
            aria-label="Segment"
            value={segment}
            onChange={(e) => setSegment(e.target.value)}
          >
            {segments.data?.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label} ({s.customers})
              </option>
            ))}
          </select>
        </label>
        <label className="block space-y-1.5 sm:col-span-2">
          <span className="text-sm leading-none font-medium">
            Message{' '}
            <span className="font-normal text-ws-muted">({'{name}'} becomes their first name)</span>
          </span>
          <textarea
            required
            minLength={10}
            maxLength={900}
            rows={3}
            aria-label="Message"
            className="border-input w-full rounded-md border bg-white p-2 text-sm"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
          />
        </label>
        <div className="space-y-1 text-sm sm:col-span-2">
          <p className="text-ws-muted" role="status">
            {chosen
              ? `${reach} of ${chosen.customers} in this segment have agreed to receive offers. Only they can be messaged; the others are left out automatically.`
              : ''}
          </p>
          <pre className="rounded-md bg-ws-bg p-2 font-sans text-xs whitespace-pre-wrap">
            {previewMessage(message, 'Meena Kapoor', 'Reply STOP to stop receiving our offers.')}
          </pre>
        </div>
        <div className="sm:col-span-2">
          {create.isError && (
            <p className="text-destructive mb-2 text-sm">{create.error.message}</p>
          )}
          <Button
            type="submit"
            disabled={create.isPending || reach === 0}
            className="bg-ws-orange text-ws-ink hover:bg-ws-orange/90"
          >
            Prepare messages
          </Button>
        </div>
      </form>
    </div>
  )
}

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const qc = useQueryClient()
  const canWrite = useAuthStore((s) => s.can('campaign:write'))
  const q = useQuery({
    queryKey: ['campaign', id],
    queryFn: () => api<CampaignDetail>(`/campaigns/${id}`),
  })
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['campaign', id] })
    void qc.invalidateQueries({ queryKey: ['campaigns'] })
  }
  const markOne = useMutation({
    mutationFn: (rid: string) => api(`/campaigns/${id}/recipients/${rid}/sent`, 'POST'),
    onSuccess: refresh,
  })
  const markAll = useMutation({
    mutationFn: () => api(`/campaigns/${id}/mark-all-sent`, 'POST'),
    onSuccess: refresh,
  })
  const [error, setError] = useState<string | null>(null)
  const c = q.data
  if (!c) return null
  const waiting = c.recipient_list.filter((r) => r.status === 'ready' && !r.opted_out_since).length
  return (
    <div
      className="space-y-3 rounded-xl border border-ws-line bg-white p-4"
      aria-label={`Campaign ${c.name}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="font-semibold text-ws-ink">{c.name}</h2>
          <p className="text-xs text-ws-muted">
            {c.segment_label} · made {when(c.created_at)} by {c.created_by_name} · {c.sent} of{' '}
            {c.recipients} sent
          </p>
          <p className="text-xs text-ws-muted">
            Left out: {c.excluded_no_consent} without consent, {c.excluded_no_phone} without a phone
            number.
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              downloadFile(`/campaigns/${id}/recipients.csv`, `campaign-${c.name}.csv`).catch((e) =>
                setError(e instanceof Error ? e.message : 'Download failed'),
              )
            }
          >
            Download list (CSV)
          </Button>
          {canWrite && (
            <Button
              size="sm"
              disabled={waiting === 0 || markAll.isPending}
              onClick={() => markAll.mutate()}
            >
              Mark all as sent
            </Button>
          )}
          <Button size="sm" variant="outline" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
      <p className="text-xs text-ws-muted">
        Each person's message opens in WhatsApp with the text ready; send it, then mark it as sent.
        Anyone who opts out in the meantime is held back automatically.
      </p>
      {(error || markOne.isError) && (
        <p className="text-destructive text-sm">{error ?? markOne.error?.message}</p>
      )}
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-ws-muted">
            <th className="py-1">Customer</th>
            <th>Phone</th>
            <th>Status</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {c.recipient_list.map((r) => (
            <tr key={r.id} className="border-t border-ws-line">
              <td className="py-1.5 font-medium text-ws-ink">{r.name}</td>
              <td>{r.phone}</td>
              <td>
                {r.opted_out_since ? (
                  <span className="text-amber-800">Opted out: will not be messaged</span>
                ) : r.status === 'sent' ? (
                  <span className="text-green-700">Sent {r.sent_at ? when(r.sent_at) : ''}</span>
                ) : (
                  'Ready to send'
                )}
              </td>
              <td className="space-x-2 text-right">
                {r.status === 'ready' && !r.opted_out_since && (
                  <>
                    <a
                      href={r.whatsapp_url}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="text-ws-blue underline"
                      aria-label={`Open WhatsApp for ${r.name}`}
                    >
                      Open WhatsApp
                    </a>
                    {canWrite && (
                      <Button
                        size="sm"
                        variant="outline"
                        aria-label={`Mark ${r.name} as sent`}
                        onClick={() => markOne.mutate(r.id)}
                      >
                        Mark sent
                      </Button>
                    )}
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** Messages to customer segments: only people who agreed to receive offers, and always with a way
 *  to stop. */
export function CampaignsPage() {
  const canWrite = useAuthStore((s) => s.can('campaign:write'))
  const [open, setOpen] = useState<string | null>(null)
  const list = useQuery({
    queryKey: ['campaigns'],
    queryFn: () => api<CampaignSummary[]>('/campaigns'),
  })
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-ws-ink">Campaigns</h1>
        <p className="text-sm text-ws-muted">
          Reach a customer segment on WhatsApp. Only customers who agreed to receive offers are ever
          included, and every message tells them how to stop.
        </p>
      </div>
      {open && <Detail id={open} onClose={() => setOpen(null)} />}
      {canWrite && <NewCampaign onMade={(c) => setOpen(c.id)} />}
      <div className="rounded-xl border border-ws-line bg-white p-3">
        <h2 className="mb-2 font-semibold text-ws-ink">Earlier campaigns</h2>
        <ul className="divide-y divide-ws-line text-sm">
          {list.data?.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-3 py-2">
              <span className="grow">
                <b className="text-ws-ink">{c.name}</b>{' '}
                <span className="text-xs text-ws-muted">
                  {c.segment_label} · {when(c.created_at)}
                </span>
              </span>
              <span className="text-xs text-ws-muted">
                {c.sent}/{c.recipients} sent
              </span>
              <Button
                size="sm"
                variant="outline"
                aria-label={`Open campaign ${c.name}`}
                onClick={() => setOpen(c.id)}
              >
                Open
              </Button>
            </li>
          ))}
        </ul>
        {list.data?.length === 0 && <p className="py-3 text-sm text-ws-muted">No campaigns yet.</p>}
      </div>
    </div>
  )
}
