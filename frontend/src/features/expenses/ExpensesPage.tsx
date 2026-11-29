import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import { fromPaise, toPaise } from '@/lib/money'
import { useActiveStore } from '@/lib/useActiveStore'
import type { Expense } from '@/lib/types'
import { useAuthStore } from '@/stores/auth'

const iso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const today = () => iso(new Date())
const monthStart = () => {
  const d = new Date()
  d.setDate(1)
  return iso(d)
}
const SELECT = 'border-input h-9 w-full rounded-md border bg-white px-2 text-sm'

const field = (label: string, input: React.ReactNode) => (
  <label className="block space-y-1.5">
    <span className="text-sm leading-none font-medium">{label}</span>
    {input}
  </label>
)

/** Rent, salaries and the other running costs, which the profit and loss report subtracts. */
export function ExpensesPage() {
  const qc = useQueryClient()
  const canWrite = useAuthStore((s) => s.can('expense:write'))
  const { storeId, stores } = useActiveStore()
  const [from, setFrom] = useState(monthStart())
  const [to, setTo] = useState(today())
  const [category, setCategory] = useState('')
  const [showVoided, setShowVoided] = useState(false)

  const cats = useQuery({
    queryKey: ['expense-categories'],
    queryFn: () => api<{ id: string; label: string }[]>('/expenses/categories'),
  })
  const params = new URLSearchParams({ from, to, limit: '500' })
  if (category) params.set('category', category)
  if (showVoided) params.set('include_voided', 'true')
  const list = useQuery({
    queryKey: ['expenses', params.toString()],
    queryFn: () => api<Expense[]>(`/expenses?${params.toString()}`),
  })
  const total = (list.data ?? [])
    .filter((e) => !e.is_voided)
    .reduce((sum, e) => sum + (toPaise(e.amount) ?? 0), 0)

  const [form, setForm] = useState({
    store: '',
    date: today(),
    category: 'rent',
    amount: '',
    description: '',
  })
  const create = useMutation({
    mutationFn: () =>
      api<Expense>('/expenses', 'POST', {
        store_id: form.store || storeId,
        expense_date: form.date,
        category: form.category,
        amount: fromPaise(toPaise(form.amount) ?? 0),
        description: form.description.trim() || null,
      }),
    onSuccess: () => {
      setForm({ ...form, amount: '', description: '' })
      void qc.invalidateQueries({ queryKey: ['expenses'] })
      void qc.invalidateQueries({ queryKey: ['report'] })
    },
  })

  const [voiding, setVoiding] = useState<string | null>(null)
  const [reason, setReason] = useState('')
  const voidIt = useMutation({
    mutationFn: (id: string) => api<Expense>(`/expenses/${id}/void`, 'POST', { reason }),
    onSuccess: () => {
      setVoiding(null)
      setReason('')
      void qc.invalidateQueries({ queryKey: ['expenses'] })
      void qc.invalidateQueries({ queryKey: ['report'] })
    },
  })

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-ws-ink">Expenses</h1>
        <p className="text-sm text-ws-muted">
          Running costs such as rent and salaries. They are subtracted in the Profit and loss
          report. A mistake is voided with a reason, never edited, so the record stays honest.
        </p>
      </div>

      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-ws-line bg-white p-3">
        <label className="space-y-1 text-xs text-ws-muted">
          From
          <input
            type="date"
            className={`${SELECT} block`}
            value={from}
            max={to}
            onChange={(e) => setFrom(e.target.value)}
          />
        </label>
        <label className="space-y-1 text-xs text-ws-muted">
          To
          <input
            type="date"
            className={`${SELECT} block`}
            value={to}
            min={from}
            onChange={(e) => setTo(e.target.value)}
          />
        </label>
        <label className="space-y-1 text-xs text-ws-muted">
          Category
          <select
            className={`${SELECT} block`}
            aria-label="Filter by category"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
          >
            <option value="">All</option>
            {cats.data?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 pb-2 text-sm">
          <input
            type="checkbox"
            checked={showVoided}
            onChange={(e) => setShowVoided(e.target.checked)}
          />
          Show voided
        </label>
        <div className="ml-auto text-right">
          <div className="text-xs text-ws-muted">Total in this period</div>
          <b className="text-lg text-ws-ink" data-testid="expense-total">
            {formatMoney(fromPaise(total))}
          </b>
        </div>
      </div>

      <div className="rounded-xl border border-ws-line bg-white p-2">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-ws-muted">
              <th className="p-2">Date</th>
              <th>Category</th>
              <th>Description</th>
              <th className="text-right">Amount</th>
              <th>Recorded by</th>
              {canWrite && <th />}
            </tr>
          </thead>
          <tbody>
            {list.data?.map((e) => (
              <tr
                key={e.id}
                className={`border-t border-ws-line align-top ${e.is_voided ? 'text-ws-muted line-through' : ''}`}
              >
                <td className="p-2 whitespace-nowrap">
                  {new Date(e.expense_date).toLocaleDateString('en-IN')}
                </td>
                <td>{e.category_label}</td>
                <td>
                  {e.description ?? '—'}
                  {e.is_voided && (
                    <div className="text-xs no-underline">
                      Voided by {e.voided_by_name}: {e.void_reason}
                    </div>
                  )}
                </td>
                <td className="text-right font-medium">{formatMoney(e.amount)}</td>
                <td>{e.created_by_name}</td>
                {canWrite && (
                  <td className="p-2 text-right">
                    {!e.is_voided &&
                      (voiding === e.id ? (
                        <div className="flex items-center justify-end gap-1">
                          <Input
                            className="w-44"
                            aria-label="Reason for voiding"
                            placeholder="Why is it wrong?"
                            value={reason}
                            onChange={(ev) => setReason(ev.target.value)}
                          />
                          <Button
                            size="sm"
                            disabled={reason.trim().length < 3 || voidIt.isPending}
                            onClick={() => voidIt.mutate(e.id)}
                          >
                            Confirm void
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => setVoiding(null)}>
                            Cancel
                          </Button>
                        </div>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          aria-label={`Void expense ${e.category_label} ${e.amount}`}
                          onClick={() => setVoiding(e.id)}
                        >
                          Void
                        </Button>
                      ))}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {list.data?.length === 0 && (
          <p className="py-6 text-center text-sm text-ws-muted">No expenses in this period.</p>
        )}
        {voidIt.isError && <p className="text-destructive p-2 text-sm">{voidIt.error.message}</p>}
      </div>

      {canWrite && (
        <div className="space-y-3 rounded-xl border border-ws-line bg-white p-4">
          <h2 className="font-semibold text-ws-ink">Record an expense</h2>
          <form
            className="grid gap-4 sm:grid-cols-3"
            onSubmit={(e) => {
              e.preventDefault()
              create.mutate()
            }}
          >
            {field(
              'Date',
              <input
                type="date"
                required
                className={SELECT}
                aria-label="Expense date"
                max={today()}
                value={form.date}
                onChange={(e) => setForm({ ...form, date: e.target.value })}
              />,
            )}
            {field(
              'Category',
              <select
                className={SELECT}
                aria-label="Expense category"
                value={form.category}
                onChange={(e) => setForm({ ...form, category: e.target.value })}
              >
                {cats.data?.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
              </select>,
            )}
            {field(
              'Amount',
              <Input
                required
                inputMode="decimal"
                aria-label="Expense amount"
                value={form.amount}
                onChange={(e) => setForm({ ...form, amount: e.target.value })}
              />,
            )}
            {stores.length > 1 &&
              field(
                'Store',
                <select
                  className={SELECT}
                  aria-label="Expense store"
                  value={form.store || storeId}
                  onChange={(e) => setForm({ ...form, store: e.target.value })}
                >
                  {stores.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>,
              )}
            <div className="sm:col-span-2">
              {field(
                'Description (optional)',
                <Input
                  aria-label="Expense description"
                  maxLength={300}
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                />,
              )}
            </div>
            <div className="sm:col-span-3">
              {create.isError && (
                <p className="text-destructive mb-2 text-sm">{create.error.message}</p>
              )}
              <Button
                type="submit"
                disabled={create.isPending || !toPaise(form.amount)}
                className="bg-ws-orange text-ws-ink hover:bg-ws-orange/90"
              >
                Record expense
              </Button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
