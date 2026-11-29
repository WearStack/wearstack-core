import { useQuery } from '@tanstack/react-query'
import { useDeferredValue, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { formatMoney } from '@/lib/format'
import type { LookupVariant } from '@/lib/types'

export interface ExchangeLine {
  variant: LookupVariant
  qty: number
}

/** Pick the replacement goods for an exchange. */
export function ExchangePicker({
  storeId,
  lines,
  onChange,
}: {
  storeId: string
  lines: ExchangeLine[]
  onChange: (lines: ExchangeLine[]) => void
}) {
  const [q, setQ] = useState('')
  const term = useDeferredValue(q.trim())
  const hits = useQuery({
    queryKey: ['lookup', storeId, term],
    enabled: term.length >= 2,
    queryFn: () =>
      api<LookupVariant[]>(`/variants/lookup?q=${encodeURIComponent(term)}&store_id=${storeId}`),
  })
  const add = (v: LookupVariant) => {
    const found = lines.find((l) => l.variant.variant_id === v.variant_id)
    onChange(
      found
        ? lines.map((l) => (l === found ? { ...l, qty: l.qty + 1 } : l))
        : [...lines, { variant: v, qty: 1 }],
    )
    setQ('')
  }

  return (
    <div className="space-y-3">
      <Input
        placeholder="Search the replacement by name, SKU or barcode…"
        aria-label="Search replacement"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      {term.length >= 2 && (
        <ul className="divide-y divide-ws-line rounded-lg border border-ws-line">
          {hits.data?.map((v) => (
            <li key={v.variant_id} className="flex items-center gap-3 p-2 text-sm">
              <span className="grow">
                <b className="text-ws-ink">{v.product_name}</b>{' '}
                <span className="text-xs text-ws-muted">
                  {[v.size, v.colour].filter(Boolean).join(' / ')} · {v.sku} · {v.quantity ?? 0} in
                  stock
                </span>
              </span>
              <b>{formatMoney(v.selling_price)}</b>
              <Button size="sm" variant="outline" onClick={() => add(v)}>
                Add {v.product_name}
              </Button>
            </li>
          ))}
          {hits.data?.length === 0 && <li className="p-2 text-sm text-ws-muted">Nothing found.</li>}
        </ul>
      )}
      <ul className="space-y-1">
        {lines.map((l) => (
          <li key={l.variant.variant_id} className="flex items-center gap-2 text-sm">
            <span className="grow">
              {l.variant.product_name}{' '}
              <span className="text-xs text-ws-muted">
                {[l.variant.size, l.variant.colour].filter(Boolean).join(' / ')}
              </span>
            </span>
            <Input
              className="w-16"
              inputMode="numeric"
              aria-label={`Replacement quantity of ${l.variant.product_name}`}
              value={l.qty}
              onChange={(e) => {
                const n = Number(e.target.value)
                onChange(
                  lines.map((x) =>
                    x === l ? { ...x, qty: Number.isInteger(n) && n > 0 ? n : 1 } : x,
                  ),
                )
              }}
            />
            <button
              className="text-xs text-ws-muted hover:text-red-600"
              aria-label={`Remove replacement ${l.variant.product_name}`}
              onClick={() => onChange(lines.filter((x) => x !== l))}
            >
              ✕
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
