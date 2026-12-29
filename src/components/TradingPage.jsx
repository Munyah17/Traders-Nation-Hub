import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../lib/api'

/*--- small tolerant helpers: MCP result shapes are discovered at runtime ----*/

function asList(value) {
  if (Array.isArray(value)) return value
  if (!value || typeof value !== 'object') return []
  for (const key of ['positions', 'orders', 'items', 'symbols', 'candles', 'bars', 'data', 'deals', 'result']) {
    if (Array.isArray(value[key])) return value[key]
  }
  return []
}

function field(obj, ...keys) {
  if (!obj) return undefined
  for (const key of keys) {
    if (obj[key] !== undefined && obj[key] !== null) return obj[key]
  }
  return undefined
}

function num(value, digits = 2) {
  const n = typeof value === 'number' ? value : parseFloat(value)
  if (Number.isNaN(n)) return '—'
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function priceDigits(symbol) {
  return /jpy/i.test(symbol || '') ? 3 : 5
}

const ORDER_TYPE_NAMES = {
  0: 'buy', 1: 'sell', 2: 'buy limit', 3: 'sell limit', 4: 'buy stop', 5: 'sell stop',
  6: 'buy stop limit', 7: 'sell stop limit',
  buy: 'buy', sell: 'sell',
  buy_limit: 'buy limit', sell_limit: 'sell limit', buy_stop: 'buy stop', sell_stop: 'sell stop',
  ORDER_TYPE_BUY: 'buy', ORDER_TYPE_SELL: 'sell',
}

function typeName(value) {
  if (value === undefined || value === null) return '—'
  return ORDER_TYPE_NAMES[value] || ORDER_TYPE_NAMES[String(value)] || String(value)
}

function isBuyType(value) {
  const name = typeName(value)
  return name.startsWith('buy')
}

function formatTime(value) {
  if (!value) return '—'
  const n = Number(value)
  const date = n && !Number.isNaN(n) && n > 1000000000
    ? new Date(n * (n > 1e12 ? 1 : 1000))
    : new Date(String(value).replace(' ', 'T') + (/[zZ]|[+-]\d{2}:?\d{2}$/.test(String(value)) ? '' : 'Z'))
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function normalizeCandle(item) {
  const open = Number(field(item, 'open', 'o'))
  const high = Number(field(item, 'high', 'h'))
  const low = Number(field(item, 'low', 'l'))
  const close = Number(field(item, 'close', 'c'))
  const time = field(item, 'time', 't', 'datetime', 'date')
  if ([open, high, low, close].some((v) => Number.isNaN(v))) return null
  return { open, high, low, close, time }
}

function firstNumber(item, ...keys) {
  const value = field(item, ...keys)
  const number = Number(value)
  return value === undefined || value === null || value === '' || Number.isNaN(number) ? undefined : number
}

function quoteDigits(row, symbol) {
  const digits = firstNumber(row, 'digits', 'price_digits')
  return digits === undefined ? priceDigits(symbol) : digits
}

function SubIcon({ id }) {
  const paths = {
    quotes: <><path d="M9 6h11M9 12h11M9 18h11" /><circle cx="5" cy="6" r="1" fill="currentColor" stroke="none" /><circle cx="5" cy="12" r="1" fill="currentColor" stroke="none" /><circle cx="5" cy="18" r="1" fill="currentColor" stroke="none" /></>,
    charts: <><path d="M4 20h16" /><path d="M7 16v-4M7 9v-1" /><rect x="6" y="12" width="2" height="4" /><path d="M12 18v-7M12 8V6" /><rect x="11" y="11" width="2" height="5" /><path d="M17 15v-2M17 9V7" /><rect x="16" y="10" width="2" height="3" /></>,
    trade: <><path d="M7 4l-3 3 3 3M4 7h11" /><path d="M17 20l3-3-3-3M20 17H9" /></>,
    history: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7v5l3.5 2" /></>,
    settings: <><circle cx="12" cy="12" r="3" /><path d="M12 2.8v2.6M12 18.6v2.6M2.8 12h2.6M18.6 12h2.6M5.5 5.5l1.8 1.8M16.7 16.7l1.8 1.8M18.5 5.5l-1.8 1.8M7.3 16.7l-1.8 1.8" /></>,
  }
  return (
    <svg className="subnav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths[id]}
    </svg>
  )
}

/*--- confirmation dialog ----------------------------------------------------*/

function ConfirmDialog({ action, onCancel, onConfirm, busy }) {
  const dialogRef = useRef(null)
  useEffect(() => {
    const el = dialogRef.current
    if (el && !el.open) el.showModal()
  }, [])
  if (!action) return null
  return (
    <dialog ref={dialogRef} className="menu-dialog" aria-label="Confirm action" onClick={(event) => { if (event.target === dialogRef.current && !busy) onCancel() }}>
      <div className="menu-dialog-card">
        <header className="menu-dialog-header">
          <h2>{action.title}</h2>
          <button type="button" className="menu-dialog-close" aria-label="Cancel" onClick={onCancel} disabled={busy}>×</button>
        </header>
        <div className="menu-dialog-body">
          <p>{action.body}</p>
          {action.warning && <p className="menu-dialog-error">{action.warning}</p>}
          <div className="menu-dialog-actions">
            <button type="button" className="secondary" onClick={onCancel} disabled={busy}>Cancel</button>
            <button type="button" className={action.danger ? 'danger' : 'primary'} onClick={onConfirm} disabled={busy}>
              {busy ? 'Sending…' : action.confirmLabel || 'Confirm'}
            </button>
          </div>
        </div>
      </div>
    </dialog>
  )
}

/*--- candlestick chart ------------------------------------------------------*/

function CandleChart({ candles, symbol }) {
  const width = 720
  const height = 300
  const padX = 8
  const padTop = 12
  const padBottom = 34
  const digits = priceDigits(symbol)
  const data = useMemo(() => candles.slice(-140), [candles])

  if (!data.length) return null
  const highs = data.map((c) => c.high)
  const lows = data.map((c) => c.low)
  const max = Math.max(...highs)
  const min = Math.min(...lows)
  const span = max - min || 1
  const plotH = height - padTop - padBottom
  const stepX = (width - padX * 2) / data.length
  const bodyW = Math.max(1, stepX * 0.62)
  const y = (price) => padTop + ((max - price) / span) * plotH

  const gridLines = 4
  const grid = Array.from({ length: gridLines + 1 }, (_, i) => {
    const price = max - (span * i) / gridLines
    return { price, y: y(price) }
  })

  return (
    <svg className="candle-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Candlestick chart for ${symbol}`}>
      {grid.map((line) => (
        <g key={line.y}>
          <line x1={padX} x2={width - padX} y1={line.y} y2={line.y} className="chart-grid" />
          <text x={width - padX} y={line.y - 3} className="chart-price-label" textAnchor="end">{line.price.toFixed(digits)}</text>
        </g>
      ))}
      {data.map((c, i) => {
        const x = padX + i * stepX + stepX / 2
        const up = c.close >= c.open
        const top = y(Math.max(c.open, c.close))
        const bottom = y(Math.min(c.open, c.close))
        return (
          <g key={i} className={up ? 'candle-up' : 'candle-down'}>
            <line x1={x} x2={x} y1={y(c.high)} y2={y(c.low)} className="candle-wick" />
            <rect x={x - bodyW / 2} y={top} width={bodyW} height={Math.max(1, bottom - top)} className="candle-body" />
          </g>
        )
      })}
    </svg>
  )
}

/*--- main page --------------------------------------------------------------*/

const TIMEFRAMES = ['M1', 'M5', 'M15', 'M30', 'H1', 'H2', 'H4', 'H6', 'H12', 'D1', 'W1', 'MN1']
const QUOTE_REFRESH_MS = 2500
const MONITOR_REFRESH_MS = 5000

export default function TradingPage({ accounts }) {
  const mcpAccounts = useMemo(() => accounts.filter((a) => a.mcp_url || a.has_mcp_api_key), [accounts])
  const usableAccounts = mcpAccounts.length ? mcpAccounts : accounts
  const [accountId, setAccountId] = useState(() => (usableAccounts[0] ? String(usableAccounts[0].id) : ''))
  const [view, setView] = useState('trade')
  const [status, setStatus] = useState(null)
  const [overview, setOverview] = useState(null)
  const [quotes, setQuotes] = useState(null)
  const [quoteError, setQuoteError] = useState('')
  const [quoteFilter, setQuoteFilter] = useState('')
  const [history, setHistory] = useState(null)
  const [chart, setChart] = useState({ candles: [], loading: false, error: '', updatedAt: '' })
  const [symbol, setSymbol] = useState('XAUUSD')
  const [timeframe, setTimeframe] = useState('H1')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [confirm, setConfirm] = useState(null)
  const [busy, setBusy] = useState(false)
  const [openingChart, setOpeningChart] = useState(false)
  const [syncedAt, setSyncedAt] = useState('')
  const [orderForm, setOrderForm] = useState({ type: 'buy', volume: '0.01', price: '', sl: '', tp: '' })
  const [modifyForm, setModifyForm] = useState(null)

  const accountParam = accountId ? `account_id=${accountId}` : ''
  const activeAccount = usableAccounts.find((a) => String(a.id) === String(accountId)) || usableAccounts[0]

  const loadStatus = useCallback(async () => {
    try {
      const data = await api.get(`/api/trading/status?${accountParam}`)
      setStatus(data)
      return data
    } catch (err) {
      setStatus({ connected: false, reason: 'error', detail: err.message })
      return null
    }
  }, [accountParam])

  const loadOverview = useCallback(async () => {
    try {
      const data = await api.get(`/api/trading/overview?${accountParam}`)
      setOverview(data)
      setSyncedAt(new Date().toLocaleTimeString())
      setError('')
    } catch (err) {
      setOverview(null)
      setError(err.message)
    }
  }, [accountParam])

  const loadQuotes = useCallback(async () => {
    try {
      const data = await api.get(`/api/trading/quotes?limit=500&${accountParam}`)
      setQuotes(data)
      setQuoteError('')
    } catch (err) {
      setQuoteError(err.message)
    }
  }, [accountParam])

  const loadHistory = useCallback(async () => {
    try {
      const data = await api.get(`/api/trading/history?${accountParam}`)
      setHistory(data)
    } catch { setHistory(null) }
  }, [accountParam])

  const loadChart = useCallback(async () => {
    if (!symbol) return
    setChart((current) => ({ ...current, loading: true, error: '' }))
    try {
      const data = await api.get(`/api/trading/chart?symbol=${encodeURIComponent(symbol)}&timeframe=${timeframe}&count=140&${accountParam}`)
      const candles = asList(data.candles).map(normalizeCandle).filter(Boolean)
      setChart({
        candles,
        loading: false,
        error: candles.length ? '' : 'no candles returned',
        updatedAt: new Date().toLocaleTimeString(),
      })
    } catch (err) {
      setChart((current) => ({ ...current, loading: false, error: err.message }))
    }
  }, [symbol, timeframe, accountParam])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setOverview(null)
      setQuotes(null)
      setQuoteError('')
      setHistory(null)
      setNotice('')
      setSyncedAt('')
      loadStatus()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [loadStatus])

  useEffect(() => {
    if (!status?.connected) return undefined
    const initial = window.setTimeout(() => {
      loadOverview()
      loadQuotes()
    }, 0)
    const timer = window.setInterval(loadOverview, MONITOR_REFRESH_MS)
    return () => {
      window.clearTimeout(initial)
      window.clearInterval(timer)
    }
  }, [status?.connected, loadOverview, loadQuotes])

  useEffect(() => {
    if (!status?.connected || view !== 'quotes') return undefined
    const initial = window.setTimeout(loadQuotes, 0)
    const timer = window.setInterval(loadQuotes, QUOTE_REFRESH_MS)
    return () => {
      window.clearTimeout(initial)
      window.clearInterval(timer)
    }
  }, [status?.connected, view, loadQuotes])

  useEffect(() => {
    if (!status?.connected || view !== 'charts') return undefined
    const initial = window.setTimeout(loadChart, 0)
    const timer = window.setInterval(loadChart, 15000)
    return () => {
      window.clearTimeout(initial)
      window.clearInterval(timer)
    }
  }, [status?.connected, view, loadChart])

  useEffect(() => {
    if (!status?.connected || view !== 'history') return undefined
    const initial = window.setTimeout(loadHistory, 0)
    const timer = window.setInterval(loadHistory, 10000)
    return () => {
      window.clearTimeout(initial)
      window.clearInterval(timer)
    }
  }, [status?.connected, view, loadHistory])

  const runAction = async (fn, successMessage) => {
    setBusy(true)
    try {
      await fn()
      setNotice(successMessage)
      setConfirm(null)
      setModifyForm(null)
      await loadOverview()
    } catch (err) {
      setError(err.message)
      setConfirm(null)
    } finally {
      setBusy(false)
    }
  }

  const positions = asList(overview?.positions)
  const pendingOrders = asList(overview?.orders)
  const quoteRows = asList(quotes?.symbols)
  const historyPositions = asList(history?.positions)
  const historyOrders = asList(history?.orders)
  const infoSource = field(overview?.account_info, 'account') || (Array.isArray(overview?.account_info) ? overview.account_info[0] : overview?.account_info) || {}
  const balance = field(infoSource, 'balance')
  const equity = field(infoSource, 'equity')
  const marginFree = field(infoSource, 'margin_free', 'free_margin')
  const openProfit = positions.reduce((total, position) => total + (firstNumber(position, 'profit', 'pnl') || 0), 0)
  const quoteNeedle = quoteFilter.trim().toLowerCase()
  const filteredQuoteRows = quoteNeedle
    ? quoteRows.filter((row) => `${field(row, 'symbol', 'name') || ''} ${field(row, 'description') || ''}`.toLowerCase().includes(quoteNeedle))
    : quoteRows
  const terminalChartAvailable = Array.isArray(status?.tools) && status.tools.includes('chart_open')

  const submitOrder = () => {
    const isMarket = orderForm.type === 'buy' || orderForm.type === 'sell'
    const volume = parseFloat(orderForm.volume)
    if (!volume || volume <= 0) {
      setError('Enter a valid volume greater than zero.')
      return
    }
    const payload = {
      account_id: Number(accountId) || undefined,
      symbol: symbol.trim().toUpperCase(),
      type: orderForm.type,
      volume,
      sl: orderForm.sl ? parseFloat(orderForm.sl) : undefined,
      tp: orderForm.tp ? parseFloat(orderForm.tp) : undefined,
    }
    if (!isMarket) {
      const price = parseFloat(orderForm.price)
      if (!price) {
        setError('Pending orders require a price.')
        return
      }
      payload.price = price
    }
    const summary = `${typeName(orderForm.type).toUpperCase()} ${volume} ${payload.symbol}${payload.price ? ` @ ${payload.price}` : ' at market'}${payload.sl ? `, SL ${payload.sl}` : ''}${payload.tp ? `, TP ${payload.tp}` : ''}`
    setConfirm({
      title: 'Confirm order',
      body: `Place ${summary} on ${activeAccount?.label || 'this account'} (${activeAccount?.environment || 'unknown environment'})?`,
      warning: activeAccount?.environment === 'live' ? 'This is a LIVE account. The order uses real money the moment you confirm.' : '',
      confirmLabel: 'Place order',
      danger: activeAccount?.environment === 'live',
      execute: () => runAction(() => api.post('/api/trading/order', payload), `Order sent: ${summary}`),
    })
  }

  const askClosePosition = (position) => {
    const ticket = field(position, 'ticket', 'id', 'position', 'position_id')
    const sym = field(position, 'symbol')
    const vol = field(position, 'volume', 'lots')
    const type = typeName(field(position, 'type', 'order_type', 'direction'))
    setConfirm({
      title: 'Close position',
      body: `Close ${type} ${vol ?? ''} ${sym ?? ''} (ticket ${ticket}) at market?`,
      warning: activeAccount?.environment === 'live' ? 'Live account — this closes the position with real money.' : '',
      confirmLabel: 'Close position',
      danger: true,
      execute: () => runAction(() => api.post(`/api/trading/positions/${ticket}/close`, { account_id: Number(accountId) || undefined }), `Position ${ticket} closed`),
    })
  }

  const askDeleteOrder = (order) => {
    const ticket = field(order, 'ticket', 'id', 'order', 'order_id')
    const sym = field(order, 'symbol')
    setConfirm({
      title: 'Delete pending order',
      body: `Delete pending order ${ticket} on ${sym ?? 'this symbol'}?`,
      confirmLabel: 'Delete order',
      danger: true,
      execute: () => runAction(() => api.post(`/api/trading/orders/${ticket}/delete`, { account_id: Number(accountId) || undefined }), `Order ${ticket} deleted`),
    })
  }

  const submitModify = () => {
    if (!modifyForm) return
    const sl = modifyForm.sl ? parseFloat(modifyForm.sl) : undefined
    const tp = modifyForm.tp ? parseFloat(modifyForm.tp) : undefined
    if (sl === undefined && tp === undefined) {
      setError('Enter at least one of SL or TP.')
      return
    }
    const ticket = modifyForm.ticket
    setConfirm({
      title: 'Modify SL / TP',
      body: `Set ${sl !== undefined ? `SL ${sl}` : ''}${sl !== undefined && tp !== undefined ? ' and ' : ''}${tp !== undefined ? `TP ${tp}` : ''} on ticket ${ticket}?`,
      confirmLabel: 'Apply',
      execute: () => runAction(
        () => api.post('/api/trading/modify', { account_id: Number(accountId) || undefined, ticket, sl, tp }),
        `Ticket ${ticket} modified`,
      ),
    })
  }

  const openModify = (item) => {
    setModifyForm({
      ticket: field(item, 'ticket', 'id', 'position', 'position_id', 'order'),
      symbol: field(item, 'symbol'),
      sl: field(item, 'sl', 'stop_loss') ?? '',
      tp: field(item, 'tp', 'take_profit') ?? '',
    })
  }

  const showChart = (nextSymbol = symbol) => {
    setSymbol(nextSymbol)
    setView('charts')
  }

  const openTerminalChart = async (nextSymbol = symbol, nextTimeframe = timeframe) => {
    setOpeningChart(true)
    setError('')
    try {
      await api.post('/api/trading/chart/open', {
        account_id: Number(accountId) || undefined,
        symbol: nextSymbol.trim().toUpperCase(),
        timeframe: nextTimeframe,
      })
      setNotice(`Opened ${nextSymbol} ${nextTimeframe} in MetaTrader`)
    } catch (err) {
      setError(err.message)
    } finally {
      setOpeningChart(false)
    }
  }

  const subnavItems = [
    { id: 'quotes', label: 'Quotes' },
    { id: 'charts', label: 'Charts' },
    { id: 'trade', label: 'Trade' },
    { id: 'history', label: 'History' },
    { id: 'settings', label: 'Settings' },
  ]

  if (!accounts.length) {
    return (
      <section className="panel wide">
        <div className="panel-header"><div><h2>Trading</h2><p>Manual trade intervention through the terminal connection.</p></div></div>
        <div className="empty-state"><strong>No accounts configured</strong><p>Add a terminal account on the Accounts page first.</p></div>
      </section>
    )
  }

  return (
    <div className="trading-page">
      <section className="panel wide trading-toolbar-panel">
        <div className="trading-toolbar">
          <label className="trading-account-picker">
            <span>Account</span>
            <select value={accountId} onChange={(event) => setAccountId(event.target.value)}>
              {usableAccounts.map((account) => (
                <option key={account.id} value={account.id}>{account.label} ({account.environment})</option>
              ))}
            </select>
          </label>
          {activeAccount && (
            <span className={`pill pill-${activeAccount.environment === 'live' ? 'warn' : 'neutral'}`}>{activeAccount.environment}</span>
          )}
          <span className={`pill pill-${status?.connected ? 'good' : 'bad'}`}>{status?.connected ? 'Terminal connected' : 'Terminal offline'}</span>
          {status?.connected && equity !== undefined && (
            <span className="trading-balance-line">
              Balance {num(balance)} · Equity {num(equity)} · Free margin {num(marginFree)}
            </span>
          )}
        </div>
        {status && !status.connected && (
          <div className="error-banner" role="alert">
            <strong>Terminal not connected</strong>
            <span>{status.detail}</span>
          </div>
        )}
        {error && status?.connected && (
          <div className="error-banner" role="alert">
            <strong>Error</strong>
            <span>{error}</span>
          </div>
        )}
        {notice && (
          <div className="notice-banner" role="status">
            <strong>Done</strong>
            <span>{notice}</span>
          </div>
        )}
      </section>

      <nav className="trading-subnav trading-subnav-top" aria-label="Trading sections">
        {subnavItems.map((item) => (
          <button key={item.id} type="button" className={view === item.id ? 'active' : ''} onClick={() => setView(item.id)}><SubIcon id={item.id} /><span>{item.label}</span></button>
        ))}
      </nav>

      {view === 'quotes' && (
        <section className="panel wide">
          <div className="panel-header">
            <div>
              <h2>Quotes</h2>
              <p>Live Market Watch bid/ask, refreshed every {QUOTE_REFRESH_MS / 1000} seconds while this tab is open.</p>
            </div>
            <div className="quote-toolbar">
              <input
                value={quoteFilter}
                onChange={(event) => setQuoteFilter(event.target.value)}
                placeholder="Filter symbols"
                aria-label="Filter symbols"
                autoComplete="off"
              />
              <span className={`pill pill-${status?.connected ? 'good' : 'bad'}`}>{status?.connected ? 'Live' : 'Offline'}</span>
              <span className="quote-updated">{quotes?.updated_at ? `Updated ${formatTime(quotes.updated_at)}` : 'Waiting for quotes'}</span>
              <button type="button" className="secondary" onClick={loadQuotes} disabled={!status?.connected}>Refresh</button>
            </div>
          </div>
          {!status?.connected && <div className="empty-state"><strong>Terminal offline</strong><p>Quotes appear when the terminal MCP connection is live.</p></div>}
          {status?.connected && quoteError && <div className="empty-state"><strong>Quotes unavailable</strong><p>{quoteError}</p></div>}
          {status?.connected && !quoteError && !quoteRows.length && <div className="empty-state"><strong>No symbols</strong><p>The terminal returned no Market Watch symbols.</p></div>}
          {status?.connected && quoteRows.length > 0 && !filteredQuoteRows.length && (
            <div className="empty-state"><strong>No matches</strong><p>No Market Watch symbol matches “{quoteFilter}”.</p></div>
          )}
          {filteredQuoteRows.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Symbol</th><th>Bid</th><th>Ask</th><th>Spread</th><th>Updated</th><th></th></tr></thead>
                <tbody>
                  {filteredQuoteRows.map((row, index) => {
                    const sym = field(row, 'symbol', 'name') || `#${index}`
                    const digits = quoteDigits(row, sym)
                    const bid = field(row, 'bid')
                    const ask = field(row, 'ask')
                    const spread = bid !== undefined && ask !== undefined ? Math.abs(ask - bid) : field(row, 'spread')
                    return (
                      <tr key={sym} className="quote-row" onDoubleClick={() => showChart(sym)} title={`Double-click to chart ${sym}`}>
                        <td data-label="Symbol">
                          <button type="button" className="quote-symbol-button" onClick={() => showChart(sym)} translate="no">{sym}</button>
                          {field(row, 'description') && <small>{field(row, 'description')}</small>}
                        </td>
                        <td data-label="Bid">{num(bid, digits)}</td>
                        <td data-label="Ask">{num(ask, digits)}</td>
                        <td data-label="Spread">{num(spread, digits)}</td>
                        <td data-label="Updated">{formatTime(field(row, 'update_time', 'updated_at'))}</td>
                        <td className="actions" data-label="Actions">
                          <button type="button" className="secondary" onClick={() => { setSymbol(sym); setView('trade') }}>Trade</button>
                          <button type="button" className="secondary" onClick={() => showChart(sym)}>Chart</button>
                          {terminalChartAvailable && <button type="button" className="secondary" onClick={() => openTerminalChart(sym)}>Terminal</button>}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {view === 'charts' && (
        <section className="panel wide">
          <div className="panel-header">
            <div>
              <h2>Charts</h2>
              <p>Live terminal candles. Open the native MT5 chart or refresh the embedded candle view.</p>
            </div>
            <div className="chart-controls">
              <input value={symbol} onChange={(event) => setSymbol(event.target.value.toUpperCase())} aria-label="Symbol" spellCheck={false} />
              <select value={timeframe} onChange={(event) => setTimeframe(event.target.value)} aria-label="Timeframe">
                {TIMEFRAMES.map((tf) => <option key={tf} value={tf}>{tf}</option>)}
              </select>
              <button type="button" className="secondary" onClick={loadChart} disabled={!status?.connected || chart.loading}>{chart.loading ? 'Loading…' : 'Reload'}</button>
              {terminalChartAvailable && (
                <button type="button" className="primary" onClick={() => openTerminalChart()} disabled={!status?.connected || openingChart}>
                  {openingChart ? 'Opening…' : 'Open in terminal'}
                </button>
              )}
            </div>
          </div>
          {!status?.connected && <div className="empty-state"><strong>Terminal offline</strong><p>Charts load when the terminal connection is live.</p></div>}
          {status?.connected && chart.error && <div className="empty-state"><strong>Chart unavailable</strong><p>{chart.error}</p></div>}
          {status?.connected && !chart.error && !chart.candles.length && !chart.loading && (
            <div className="empty-state"><strong>No candles</strong><p>Pick a symbol and timeframe, then reload.</p></div>
          )}
          {chart.candles.length > 0 && (
            <>
              <div className="chart-title-row">
                <strong translate="no">{symbol}</strong>
                <span className="pill pill-neutral">{timeframe}</span>
                <span className="chart-last-price">{num(chart.candles[chart.candles.length - 1].close, priceDigits(symbol))}</span>
                <span className="chart-updated">Updated {chart.updatedAt || '—'}</span>
              </div>
              <div className="chart-click-surface" onDoubleClick={() => terminalChartAvailable && openTerminalChart()} title={terminalChartAvailable ? 'Double-click to open this chart in MetaTrader' : undefined}>
                <CandleChart candles={chart.candles} symbol={symbol} />
              </div>
            </>
          )}
        </section>
      )}

      {view === 'trade' && (
        <>
          <section className="panel wide trade-monitor-panel">
            <div className="panel-header">
              <div><h2>Trade Monitor</h2><p>Live account exposure and operations. Refreshes every {MONITOR_REFRESH_MS / 1000} seconds.</p></div>
              <div className="monitor-actions">
                <span className="trade-synced">{syncedAt ? `Synced ${syncedAt}` : 'Waiting for terminal'}</span>
                <button type="button" className="secondary" onClick={loadOverview} disabled={!status?.connected}>Refresh</button>
              </div>
            </div>
            <div className="trade-monitor-grid" aria-live="polite">
              <div className="monitor-metric"><span>Open positions</span><strong>{positions.length}</strong></div>
              <div className="monitor-metric"><span>Pending orders</span><strong>{pendingOrders.length}</strong></div>
              <div className="monitor-metric"><span>Floating P/L</span><strong className={openProfit >= 0 ? 'profit-text' : 'loss-text'}>{num(openProfit)}</strong></div>
              <div className="monitor-metric"><span>Equity</span><strong>{num(equity)}</strong></div>
              <div className="monitor-metric"><span>Free margin</span><strong>{num(marginFree)}</strong></div>
            </div>
          </section>

          <section className="panel wide">
            <div className="panel-header"><div><h2>Open Positions</h2><p>Live positions on the connected account.</p></div><span className="pill pill-neutral">{positions.length}</span></div>
            {!status?.connected && <div className="empty-state"><strong>Terminal offline</strong><p>Positions appear when the terminal connection is live.</p></div>}
            {status?.connected && !positions.length && <div className="empty-state"><strong>No open positions</strong><p>The account has no open positions right now.</p></div>}
            {positions.length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Ticket</th><th>Symbol</th><th>Type</th><th>Volume</th><th>Open price</th><th>Current</th><th>S/L</th><th>T/P</th><th>Profit</th><th>Actions</th></tr></thead>
                  <tbody>
                    {positions.map((position) => {
                      const ticket = field(position, 'ticket', 'id', 'position', 'position_id')
                      const sym = field(position, 'symbol')
                      const type = typeName(field(position, 'type', 'order_type', 'direction'))
                      const profit = Number(field(position, 'profit', 'pnl') ?? 0)
                      return (
                        <tr key={ticket}>
                          <td data-label="Ticket">{ticket}</td>
                          <td data-label="Symbol"><strong translate="no">{sym}</strong></td>
                          <td data-label="Type"><span className={isBuyType(field(position, 'type', 'order_type', 'direction')) ? 'profit-text' : 'loss-text'}>{type}</span></td>
                          <td data-label="Volume">{field(position, 'volume', 'lots')}</td>
                          <td data-label="Open price">{num(field(position, 'price_open', 'open_price', 'price'), priceDigits(sym))}</td>
                          <td data-label="Current">{num(field(position, 'price_current', 'current_price', 'close_price'), priceDigits(sym))}</td>
                          <td data-label="S/L">{num(field(position, 'sl', 'stop_loss'), priceDigits(sym))}</td>
                          <td data-label="T/P">{num(field(position, 'tp', 'take_profit'), priceDigits(sym))}</td>
                          <td data-label="Profit"><span className={profit >= 0 ? 'profit-text' : 'loss-text'}>{num(profit)}</span></td>
                          <td className="actions" data-label="Actions">
                            <button type="button" className="secondary" onClick={() => showChart(sym)}>Chart</button>
                            <button type="button" className="secondary" onClick={() => openModify(position)}>SL/TP</button>
                            <button type="button" className="danger-outline" onClick={() => askClosePosition(position)}>Close</button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="panel wide">
            <div className="panel-header"><div><h2>Pending Orders</h2><p>Limit and stop orders waiting to trigger.</p></div><span className="pill pill-neutral">{pendingOrders.length}</span></div>
            {status?.connected && !pendingOrders.length && <div className="empty-state"><strong>No pending orders</strong><p>Nothing waiting to trigger.</p></div>}
            {!status?.connected && <div className="empty-state"><strong>Terminal offline</strong><p>Orders appear when the terminal connection is live.</p></div>}
            {pendingOrders.length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Ticket</th><th>Symbol</th><th>Type</th><th>Volume</th><th>Price</th><th>S/L</th><th>T/P</th><th>Actions</th></tr></thead>
                  <tbody>
                    {pendingOrders.map((order) => {
                      const ticket = field(order, 'ticket', 'id', 'order', 'order_id')
                      const sym = field(order, 'symbol')
                      return (
                        <tr key={ticket}>
                          <td data-label="Ticket">{ticket}</td>
                          <td data-label="Symbol"><strong translate="no">{sym}</strong></td>
                          <td data-label="Type">{typeName(field(order, 'type', 'order_type'))}</td>
                          <td data-label="Volume">{field(order, 'volume', 'lots')}</td>
                          <td data-label="Price">{num(field(order, 'price', 'price_open'), priceDigits(sym))}</td>
                          <td data-label="S/L">{num(field(order, 'sl', 'stop_loss'), priceDigits(sym))}</td>
                          <td data-label="T/P">{num(field(order, 'tp', 'take_profit'), priceDigits(sym))}</td>
                          <td className="actions" data-label="Actions">
                            <button type="button" className="secondary" onClick={() => showChart(sym)}>Chart</button>
                            <button type="button" className="secondary" onClick={() => openModify(order)}>SL/TP</button>
                            <button type="button" className="danger-outline" onClick={() => askDeleteOrder(order)}>Delete</button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="panel wide order-secondary-panel">
            <details>
              <summary>
                <div><h2>New Order</h2><p>Secondary manual action — confirmation required before anything is sent.</p></div>
                <span className="pill pill-neutral">Secondary</span>
              </summary>
              <div className="order-form">
                <label>
                  <span>Symbol</span>
                  <input value={symbol} onChange={(event) => setSymbol(event.target.value.toUpperCase())} spellCheck={false} autoComplete="off" />
                </label>
                <label>
                  <span>Type</span>
                  <select value={orderForm.type} onChange={(event) => setOrderForm({ ...orderForm, type: event.target.value })}>
                    <option value="buy">Market Buy</option>
                    <option value="sell">Market Sell</option>
                    <option value="buy_limit">Buy Limit</option>
                    <option value="sell_limit">Sell Limit</option>
                    <option value="buy_stop">Buy Stop</option>
                    <option value="sell_stop">Sell Stop</option>
                  </select>
                </label>
                <label>
                  <span>Volume</span>
                  <input value={orderForm.volume} onChange={(event) => setOrderForm({ ...orderForm, volume: event.target.value })} inputMode="decimal" autoComplete="off" />
                </label>
                {orderForm.type !== 'buy' && orderForm.type !== 'sell' && (
                  <label>
                    <span>Price</span>
                    <input value={orderForm.price} onChange={(event) => setOrderForm({ ...orderForm, price: event.target.value })} inputMode="decimal" autoComplete="off" placeholder="required" />
                  </label>
                )}
                <label>
                  <span>Stop loss</span>
                  <input value={orderForm.sl} onChange={(event) => setOrderForm({ ...orderForm, sl: event.target.value })} inputMode="decimal" autoComplete="off" placeholder="optional" />
                </label>
                <label>
                  <span>Take profit</span>
                  <input value={orderForm.tp} onChange={(event) => setOrderForm({ ...orderForm, tp: event.target.value })} inputMode="decimal" autoComplete="off" placeholder="optional" />
                </label>
                <div className="order-form-actions">
                  <button type="button" className="primary" onClick={submitOrder} disabled={!status?.connected}>Review order</button>
                </div>
              </div>
            </details>
          </section>
        </>
      )}

      {view === 'history' && (
        <section className="panel wide">
          <div className="panel-header"><div><h2>History</h2><p>Closed positions and order history from the terminal.</p></div><button type="button" className="secondary" onClick={loadHistory}>Reload</button></div>
          {!status?.connected && <div className="empty-state"><strong>Terminal offline</strong><p>History appears when the terminal connection is live.</p></div>}
          {status?.connected && !historyPositions.length && !historyOrders.length && (
            <div className="empty-state"><strong>No history yet</strong><p>Closed trades and orders will appear here.</p></div>
          )}
          {historyPositions.length > 0 && (
            <>
              <h3 className="history-section-title">Closed positions</h3>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Ticket</th><th>Symbol</th><th>Type</th><th>Volume</th><th>Open</th><th>Close</th><th>Profit</th><th>Time</th></tr></thead>
                  <tbody>
                    {historyPositions.map((position) => {
                      const ticket = field(position, 'ticket', 'id', 'position')
                      const sym = field(position, 'symbol')
                      const profit = Number(field(position, 'profit', 'pnl') ?? 0)
                      return (
                        <tr key={ticket}>
                          <td data-label="Ticket">{ticket}</td>
                          <td data-label="Symbol"><strong translate="no">{sym}</strong></td>
                          <td data-label="Type">{typeName(field(position, 'type', 'order_type'))}</td>
                          <td data-label="Volume">{field(position, 'volume')}</td>
                          <td data-label="Open">{num(field(position, 'price_open', 'open_price'), priceDigits(sym))}</td>
                          <td data-label="Close">{num(field(position, 'price_close', 'close_price'), priceDigits(sym))}</td>
                          <td data-label="Profit"><span className={profit >= 0 ? 'profit-text' : 'loss-text'}>{num(profit)}</span></td>
                          <td data-label="Time">{formatTime(field(position, 'time_close', 'close_time', 'time'))}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
          {historyOrders.length > 0 && (
            <>
              <h3 className="history-section-title">Orders</h3>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Ticket</th><th>Symbol</th><th>Type</th><th>Volume</th><th>Price</th><th>State</th><th>Time</th></tr></thead>
                  <tbody>
                    {historyOrders.map((order) => {
                      const ticket = field(order, 'ticket', 'id', 'order')
                      const sym = field(order, 'symbol')
                      return (
                        <tr key={ticket}>
                          <td data-label="Ticket">{ticket}</td>
                          <td data-label="Symbol"><strong translate="no">{sym}</strong></td>
                          <td data-label="Type">{typeName(field(order, 'type', 'order_type'))}</td>
                          <td data-label="Volume">{field(order, 'volume')}</td>
                          <td data-label="Price">{num(field(order, 'price', 'price_open'), priceDigits(sym))}</td>
                          <td data-label="State">{field(order, 'state', 'status') ?? '—'}</td>
                          <td data-label="Time">{formatTime(field(order, 'time_done', 'time', 'time_setup'))}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      )}

      {view === 'settings' && (
        <section className="panel wide">
          <div className="panel-header"><div><h2>Trading Settings</h2><p>Per-account trading preferences for this page.</p></div></div>
          <div className="trading-settings-copy">
            <p>Order placement always asks for confirmation before anything is sent to the terminal. On live accounts the confirmation carries an explicit real-money warning.</p>
            <p>General app settings (theme, refresh interval) live in the profile menu in the header. Account connection details (MCP endpoint, API key) are managed on the Accounts page.</p>
          </div>
        </section>
      )}

      {modifyForm && (
        <div className="modify-bar" role="form" aria-label="Modify stop loss and take profit">
          <strong>SL/TP — ticket {modifyForm.ticket}{modifyForm.symbol ? ` (${modifyForm.symbol})` : ''}</strong>
          <label><span>S/L</span><input value={modifyForm.sl} onChange={(event) => setModifyForm({ ...modifyForm, sl: event.target.value })} inputMode="decimal" /></label>
          <label><span>T/P</span><input value={modifyForm.tp} onChange={(event) => setModifyForm({ ...modifyForm, tp: event.target.value })} inputMode="decimal" /></label>
          <button type="button" className="primary" onClick={submitModify}>Apply</button>
          <button type="button" className="secondary" onClick={() => setModifyForm(null)}>Cancel</button>
        </div>
      )}

      <nav className="trading-subnav trading-subnav-bottom" aria-label="Trading sections">
        {subnavItems.map((item) => (
          <button key={item.id} type="button" className={view === item.id ? 'active' : ''} onClick={() => setView(item.id)}><SubIcon id={item.id} /><span>{item.label}</span></button>
        ))}
      </nav>

      {confirm && (
        <ConfirmDialog
          action={confirm}
          busy={busy}
          onCancel={() => setConfirm(null)}
          onConfirm={confirm.execute}
        />
      )}
    </div>
  )
}
