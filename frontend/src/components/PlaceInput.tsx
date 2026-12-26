import { useEffect, useId, useState } from 'react'
import { LoaderCircle, MapPin, X } from 'lucide-react'
import { fetchJson } from '../api/client'
import type { GeocodeResult } from '../types/routing'

export function PlaceInput({
  label,
  place,
  change,
}: {
  label: string
  place: GeocodeResult | null
  change: (p: GeocodeResult | null) => void
}) {
  const id = useId()
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<GeocodeResult[]>([])
  const [index, setIndex] = useState(0)
  const [message, setMessage] = useState('')
  const show = open && !place && !!query.trim()
  useEffect(() => {
    if (!show) return
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const results = await fetchJson<GeocodeResult[]>(
          '/api/geocode/?q=' + encodeURIComponent(query.trim()),
          { signal: controller.signal },
        )
        if (controller.signal.aborted) return
        setItems(results)
        setIndex(0)
        setMessage(results.length ? '' : 'No places found. Try a nearby city.')
      } catch {
        if (!controller.signal.aborted)
          setMessage('Place search unavailable. Try again.')
      }
    }, 300)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query, show])
  function edit(value: string) {
    change(null)
    setQuery(value)
    setOpen(true)
    setItems([])
    setMessage('Searching…')
  }
  function select(item: GeocodeResult) {
    change(item)
    setOpen(false)
    setQuery('')
  }
  return (
    <div className="place">
      <label htmlFor={id}>{label}</label>
      <div className="field">
        <span className={label === 'Origin' ? 'origin-dot' : 'dest-dot'} />
        <input
          role="combobox"
          id={id}
          aria-autocomplete="list"
          aria-expanded={show}
          aria-controls={id + '-list'}
          aria-activedescendant={show && items[index] ? id + index : undefined}
          autoComplete="off"
          value={place?.label ?? query}
          placeholder="Search city or address"
          onFocus={(e) => {
            e.target.select()
            setOpen(true)
          }}
          onBlur={() => setOpen(false)}
          onChange={(e) => edit(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setOpen(false)
            if (!show || !items.length) return
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              setIndex(
                (index + (e.key === 'ArrowDown' ? 1 : -1) + items.length) %
                  items.length,
              )
            }
            if (e.key === 'Enter') {
              e.preventDefault()
              select(items[index]!)
            }
          }}
        />
        {show && message === 'Searching…' ? (
          <LoaderCircle size={16} className="animate-spin" />
        ) : (
          (place || query) && (
            <button
              type="button"
              aria-label={'Clear ' + label}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                edit('')
                document.getElementById(id)?.focus()
              }}
            >
              <X size={15} />
            </button>
          )
        )}
      </div>
      {show && (
        <div className="suggestions" id={id + '-list'} role="listbox">
          {message && <p role="status">{message}</p>}
          {items.map((item, i) => (
            <button
              key={i}
              type="button"
              role="option"
              id={id + i}
              aria-selected={index === i}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => select(item)}
            >
              <MapPin size={15} />
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
