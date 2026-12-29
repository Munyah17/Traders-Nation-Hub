import { Children, cloneElement, useCallback, useEffect, useId, useRef, useState } from 'react'
import { api } from '../lib/api'

const MAX_FILE_BYTES = 8 * 1024 * 1024

const roleOptions = [
  { value: 'auto', label: 'Auto-detect structured data' },
  { value: 'market-bars', label: 'Market OHLC bars' },
  { value: 'macro-series', label: 'Macro / custom time series' },
  { value: 'economic-events', label: 'Economic calendar events' },
  { value: 'reference', label: 'Reference material only' },
]

const timeframes = ['M1', 'M5', 'M15', 'M30', 'H1', 'H2', 'H4', 'H6', 'H12', 'D1', 'D3', 'W1', 'D14', 'D30', 'MN1', 'MN3', 'MN6']

function formatBytes(value) {
  const bytes = Number(value || 0)
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes} B`
}

function formatDateTime(value) {
  if (!value) return 'unknown time'
  const date = new Date(String(value).includes('T') ? value : String(value).replace(' ', 'T'))
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error(`Could not read ${file.name}`))
    reader.onload = () => {
      const result = String(reader.result || '')
      const comma = result.indexOf(',')
      resolve(comma >= 0 ? result.slice(comma + 1) : result)
    }
    reader.readAsDataURL(file)
  })
}

function HubField({ label, hint, children }) {
  const id = useId()
  const hintId = useId()
  const childArray = Children.toArray(children)
  const control = childArray.find((child) => child && ['input', 'select', 'textarea'].includes(child.type))
  const controlId = control?.props?.id || id
  const rendered = control
    ? childArray.map((child) => (child === control
      ? cloneElement(control, { id: controlId, 'aria-describedby': hint ? hintId : control.props['aria-describedby'] })
      : child))
    : children
  return (
    <div className="field">
      <label className="field-label" htmlFor={controlId}>{label}</label>
      {rendered}
      {hint && <small className="field-hint" id={hintId}>{hint}</small>}
    </div>
  )
}

function statusTone(status) {
  if (status === 'ingested') return 'good'
  if (status === 'ingested-with-warnings' || status === 'stored-with-warnings') return 'warn'
  if (status === 'error') return 'bad'
  return 'muted'
}

function trainingUseLabel(value) {
  return {
    'market-bars': 'market bars',
    'macro-series': 'macro series',
    'economic-events': 'calendar events',
    reference: 'reference only',
  }[value] || value || 'reference only'
}

export default function MLKnowledgeHub({ defaultSymbol = 'XAUUSD', defaultTimeframe = 'M15', onDatasetChanged }) {
  const fileInputRef = useRef(null)
  const [context, setContext] = useState({ data_role: 'auto', symbol: defaultSymbol, timeframe: defaultTimeframe, series_id: '' })
  const [textForm, setTextForm] = useState({ title: '', content: '' })
  const [linkForm, setLinkForm] = useState({ title: '', url: '' })
  const [items, setItems] = useState([])
  const [summary, setSummary] = useState(null)
  const [busyAction, setBusyAction] = useState('')
  const [feedback, setFeedback] = useState('')
  const [error, setError] = useState('')

  const loadKnowledge = useCallback(async () => {
    try {
      const payload = await api.get('/api/training/knowledge?limit=40')
      setItems(payload?.items || [])
      setSummary(payload?.summary || null)
    } catch {
      setItems([])
      setSummary(null)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    const loadInitial = async () => {
      try {
        const payload = await api.get('/api/training/knowledge?limit=40')
        if (cancelled) return
        setItems(payload?.items || [])
        setSummary(payload?.summary || null)
      } catch {
        if (cancelled) return
        setItems([])
        setSummary(null)
      }
    }
    loadInitial()
    return () => {
      cancelled = true
    }
  }, [])

  async function finishIngestion(message) {
    await loadKnowledge()
    if (onDatasetChanged) await onDatasetChanged()
    setFeedback(message)
  }

  async function submitFiles(event) {
    event.preventDefault()
    setError('')
    setFeedback('')
    const files = Array.from(fileInputRef.current?.files || [])
    if (!files.length) {
      setError('Choose at least one file to upload.')
      return
    }
    const oversized = files.find((file) => file.size > MAX_FILE_BYTES)
    if (oversized) {
      setError(`${oversized.name} exceeds the 8 MB per-file safety limit.`)
      return
    }
    setBusyAction('files')
    try {
      const results = []
      for (const file of files) {
        const content_base64 = await readFileAsBase64(file)
        const result = await api.post('/api/training/knowledge/file', {
          title: file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '),
          filename: file.name,
          mime_type: file.type || '',
          content_base64,
          ...context,
        })
        results.push(result)
      }
      if (fileInputRef.current) fileInputRef.current.value = ''
      const structured = results.filter((item) => item.training_use && item.training_use !== 'reference').length
      await finishIngestion(`Uploaded ${results.length} file${results.length === 1 ? '' : 's'}; ${structured} supplied structured training data.`)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusyAction('')
    }
  }

  async function submitText(event) {
    event.preventDefault()
    setError('')
    setFeedback('')
    if (!textForm.content.trim()) {
      setError('Paste or type material before saving it.')
      return
    }
    setBusyAction('text')
    try {
      const result = await api.post('/api/training/knowledge/text', {
        title: textForm.title,
        content: textForm.content,
        ...context,
      })
      setTextForm({ title: '', content: '' })
      await finishIngestion(result.training_use && result.training_use !== 'reference'
        ? 'Pasted material saved and structured rows were added for the next training run.'
        : 'Pasted material saved as reference context.')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusyAction('')
    }
  }

  async function submitLink(event) {
    event.preventDefault()
    setError('')
    setFeedback('')
    if (!linkForm.url.trim()) {
      setError('Enter a public http:// or https:// link first.')
      return
    }
    setBusyAction('link')
    try {
      const result = await api.post('/api/training/knowledge/link', {
        title: linkForm.title,
        url: linkForm.url.trim(),
        ...context,
      })
      setLinkForm({ title: '', url: '' })
      await finishIngestion(result.training_use && result.training_use !== 'reference'
        ? 'Link fetched and structured rows were added for the next training run.'
        : 'Link fetched and stored as reference context.')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusyAction('')
    }
  }

  const totalItems = (summary?.items || []).reduce((total, item) => total + Number(item.items || 0), 0)
  const marketRows = summary?.training_rows?.market_bars?.rows || 0
  const macroSeries = summary?.training_rows?.macro_series?.series || 0
  const calendarRows = summary?.training_rows?.economic_events?.rows || 0

  return (
    <section className="panel knowledge-hub training-materials" aria-labelledby="knowledge-hub-title">
      <div className="panel-header">
        <div>
          <h2 id="knowledge-hub-title">Learning Materials</h2>
          <p>Upload files, paste data or notes, and fetch public links. Structured rows become training inputs; reference material stays auditable context.</p>
        </div>
        <span className="pill pill-good">{totalItems} stored</span>
      </div>

      <div className="metric-strip" role="group" aria-label="User supplied training data coverage">
        <span>User bars <strong>{marketRows}</strong></span>
        <span>User macro series <strong>{macroSeries}</strong></span>
        <span>User events <strong>{calendarRows}</strong></span>
      </div>

      <div className="knowledge-context" aria-label="Shared structured-data import settings">
        <HubField label="Interpret as" hint="Auto-detect looks for timestamped OHLC, value, or event tables.">
          <select name="knowledge-data-role" value={context.data_role} onChange={(event) => setContext({ ...context, data_role: event.target.value })}>
            {roleOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </HubField>
        <HubField label="Symbol">
          <input name="knowledge-symbol" autoComplete="off" spellCheck={false} value={context.symbol} onChange={(event) => setContext({ ...context, symbol: event.target.value })} />
        </HubField>
        <HubField label="Timeframe">
          <select name="knowledge-timeframe" value={context.timeframe} onChange={(event) => setContext({ ...context, timeframe: event.target.value })}>
            {timeframes.map((timeframe) => <option key={timeframe}>{timeframe}</option>)}
          </select>
        </HubField>
        <HubField label="Series key" hint="Optional custom macro series name; defaults to the material title.">
          <input name="knowledge-series" autoComplete="off" spellCheck={false} value={context.series_id} onChange={(event) => setContext({ ...context, series_id: event.target.value })} />
        </HubField>
      </div>

      {error && <div className="knowledge-feedback error" role="alert">{error}</div>}
      {feedback && <div className="knowledge-feedback success" role="status">{feedback}</div>}

      <div className="knowledge-input-grid">
        <form className="knowledge-input-card" onSubmit={submitFiles} aria-labelledby="knowledge-file-title">
          <div className="knowledge-input-heading">
            <h3 id="knowledge-file-title">Upload files</h3>
            <span>CSV, JSON, text, Markdown, PDF, or images. Maximum 8 MB each.</span>
          </div>
          <HubField label="Files">
            <input
              ref={fileInputRef}
              name="knowledge-files"
              type="file"
              multiple
              accept=".csv,.tsv,.json,.txt,.md,.pdf,.png,.jpg,.jpeg,.webp,.gif,.bmp,text/csv,text/plain,application/json,application/pdf,image/*"
            />
          </HubField>
          <button type="submit" className="primary" disabled={Boolean(busyAction)}>{busyAction === 'files' ? 'Uploading…' : 'Upload Materials'}</button>
        </form>

        <form className="knowledge-input-card" onSubmit={submitText} aria-labelledby="knowledge-text-title">
          <div className="knowledge-input-heading">
            <h3 id="knowledge-text-title">Paste or type data</h3>
            <span>Use CSV/JSON tables for trainable rows, or notes for reference context.</span>
          </div>
          <HubField label="Title">
            <input name="knowledge-text-name" autoComplete="off" value={textForm.title} onChange={(event) => setTextForm({ ...textForm, title: event.target.value })} placeholder="Example: broker spread observations" />
          </HubField>
          <HubField label="Material" hint="Market CSV example: timestamp,open,high,low,close,volume. Macro CSV example: timestamp,value.">
            <textarea name="knowledge-text-content" rows={7} value={textForm.content} onChange={(event) => setTextForm({ ...textForm, content: event.target.value })} placeholder={'timestamp,open,high,low,close,volume\n2026-01-01T00:00:00Z,2400.1,2401.2,2399.8,2400.7,120'} />
          </HubField>
          <button type="submit" className="primary" disabled={Boolean(busyAction)}>{busyAction === 'text' ? 'Saving…' : 'Save Material'}</button>
        </form>

        <form className="knowledge-input-card" onSubmit={submitLink} aria-labelledby="knowledge-link-title">
          <div className="knowledge-input-heading">
            <h3 id="knowledge-link-title">Fetch a public link</h3>
            <span>CSV, JSON, HTML, PDF, or image URLs. Private and local-network addresses are blocked.</span>
          </div>
          <HubField label="Title">
            <input name="knowledge-link-name" autoComplete="off" value={linkForm.title} onChange={(event) => setLinkForm({ ...linkForm, title: event.target.value })} placeholder="Optional descriptive title" />
          </HubField>
          <HubField label="URL">
            <input name="knowledge-link-url" type="url" inputMode="url" autoComplete="off" autoCorrect="off" autoCapitalize="none" spellCheck={false} value={linkForm.url} onChange={(event) => setLinkForm({ ...linkForm, url: event.target.value })} placeholder="https://example.com/data.csv" />
          </HubField>
          <button type="submit" className="primary" disabled={Boolean(busyAction)}>{busyAction === 'link' ? 'Fetching…' : 'Fetch Link'}</button>
        </form>
      </div>

      <div className="knowledge-boundary" role="note">
        <strong>Training boundary:</strong> only validated timestamped rows become model features when the next training job runs. Documents, notes, links, PDFs, and images do not create trading signals by themselves, and existing finished models do not change retroactively.
      </div>

      <div className="knowledge-library">
        <div className="record-heading">
          <h3>Material library</h3>
          <span className="pill pill-muted">{items.length} shown</span>
        </div>
        {items.length ? (
          <div className="knowledge-item-list">
            {items.map((item) => {
              const report = item.ingest_report || {}
              const rowsInserted = report.rows_inserted ?? report.rows_inserted_or_updated
              return (
                <article className="knowledge-item" key={item.id}>
                  <div className="knowledge-item-head">
                    <div>
                      <strong>{item.title}</strong>
                      <small>{item.kind} · {item.detected_format || 'unknown'} · {formatBytes(item.byte_size)} · {formatDateTime(item.created_at)}</small>
                    </div>
                    <span className={`pill pill-${statusTone(item.status)}`}>{item.status?.replaceAll('-', ' ') || 'stored'}</span>
                  </div>
                  <div className="knowledge-item-meta">
                    <span>{trainingUseLabel(item.training_use)}</span>
                    {rowsInserted != null && <span>{rowsInserted} rows added</span>}
                    {report.rows_rejected ? <span>{report.rows_rejected} rejected</span> : null}
                    {item.filename && <span translate="no">{item.filename}</span>}
                  </div>
                  {item.excerpt && <p>{item.excerpt}</p>}
                  {(report.error || report.note || report.next_step) && (
                    <small className="knowledge-item-note">{report.error || report.note || report.next_step}</small>
                  )}
                </article>
              )
            })}
          </div>
        ) : (
          <div className="empty-state">
            <strong>No learning materials yet</strong>
            <p>Upload structured market/macro/calendar data or save documents and notes for future research review.</p>
          </div>
        )}
      </div>
    </section>
  )
}
