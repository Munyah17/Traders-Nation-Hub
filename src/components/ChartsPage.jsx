import { useEffect, useMemo, useRef, useState } from 'react'
import { CandlestickSeries, ColorType, HistogramSeries, LineSeries, createChart } from 'lightweight-charts'
import { api } from '../lib/api'
import { useColorScheme } from '../lib/useColorScheme'

const LIMITS = [300, 500, 1000, 2000]
const PANES = [
  { id: 'none', label: 'No pane' },
  { id: 'rsi', label: 'RSI 14' },
  { id: 'macd', label: 'MACD 12·26·9' },
]
const QUICK_SYMBOLS = [
  'XAUUSD', 'EURUSD', 'GBPUSD', 'USDJPY', 'USDCAD', 'USDCHF', 'AUDUSD', 'NZDUSD',
  'EURJPY', 'GBPJPY', 'BTCUSD', 'ETHUSD', 'US500', 'NAS100', 'US30', 'DXY', 'USOIL',
]

function barTime(timestamp) {
  return Math.floor(Date.parse(timestamp) / 1000)
}

function sma(bars, period) {
  const out = []
  let sum = 0
  for (let i = 0; i < bars.length; i++) {
    sum += bars[i].close
    if (i >= period) sum -= bars[i - period].close
    if (i >= period - 1) out.push({ time: barTime(bars[i].timestamp), value: sum / period })
  }
  return out
}

function ema(bars, period) {
  const out = []
  const k = 2 / (period + 1)
  let prev = null
  for (let i = 0; i < bars.length; i++) {
    prev = prev === null ? bars[i].close : bars[i].close * k + prev * (1 - k)
    if (i >= period - 1) out.push({ time: barTime(bars[i].timestamp), value: prev })
  }
  return out
}

function bollinger(bars, period = 20, mult = 2) {
  const mid = []
  const upper = []
  const lower = []
  for (let i = period - 1; i < bars.length; i++) {
    let sum = 0
    for (let j = i - period + 1; j <= i; j++) sum += bars[j].close
    const mean = sum / period
    let variance = 0
    for (let j = i - period + 1; j <= i; j++) variance += (bars[j].close - mean) ** 2
    const sd = Math.sqrt(variance / period)
    const time = barTime(bars[i].timestamp)
    mid.push({ time, value: mean })
    upper.push({ time, value: mean + mult * sd })
    lower.push({ time, value: mean - mult * sd })
  }
  return { mid, upper, lower }
}

function macd(bars, fast = 12, slow = 26, signal = 9) {
  const kf = 2 / (fast + 1)
  const ks = 2 / (slow + 1)
  const ksig = 2 / (signal + 1)
  let ef = null
  let es = null
  let sig = null
  const macdLine = []
  const signalLine = []
  const histogram = []
  for (let i = 0; i < bars.length; i++) {
    ef = ef === null ? bars[i].close : bars[i].close * kf + ef * (1 - kf)
    es = es === null ? bars[i].close : bars[i].close * ks + es * (1 - ks)
    const macdValue = ef - es
    sig = sig === null ? macdValue : macdValue * ksig + sig * (1 - ksig)
    if (i >= slow - 1) {
      const time = barTime(bars[i].timestamp)
      macdLine.push({ time, value: macdValue })
      signalLine.push({ time, value: sig })
      const diff = macdValue - sig
      histogram.push({ time, value: diff, color: diff >= 0 ? 'rgba(46,160,110,0.55)' : 'rgba(212,83,107,0.55)' })
    }
  }
  return { macdLine, signalLine, histogram }
}

function rsi(bars, period = 14) {
  const out = []
  let gain = 0
  let loss = 0
  for (let i = 1; i < bars.length; i++) {
    const change = bars[i].close - bars[i - 1].close
    const up = Math.max(change, 0)
    const down = Math.max(-change, 0)
    if (i <= period) {
      gain += up
      loss += down
      if (i === period) {
        gain /= period
        loss /= period
        out.push({ time: barTime(bars[i].timestamp), value: loss === 0 ? 100 : 100 - 100 / (1 + gain / loss) })
      }
    } else {
      gain = (gain * (period - 1) + up) / period
      loss = (loss * (period - 1) + down) / period
      out.push({ time: barTime(bars[i].timestamp), value: loss === 0 ? 100 : 100 - 100 / (1 + gain / loss) })
    }
  }
  return out
}

function atr(bars, period = 14) {
  if (bars.length < period + 1) return null
  let sum = 0
  for (let i = bars.length - period; i < bars.length; i++) {
    const previousClose = bars[i - 1].close
    sum += Math.max(
      bars[i].high - bars[i].low,
      Math.abs(bars[i].high - previousClose),
      Math.abs(bars[i].low - previousClose),
    )
  }
  return sum / period
}

function fmt(value, digits = 5) {
  const n = typeof value === 'number' ? value : parseFloat(value)
  if (Number.isNaN(n)) return '—'
  return n.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: digits })
}

export default function ChartsPage() {
  const { renderedColorScheme } = useColorScheme()
  const containerRef = useRef(null)
  const chartRef = useRef(null)
  const seriesRef = useRef([])
  const barsRef = useRef(new Map())
  const [symbols, setSymbols] = useState([])
  const [publicFeeds, setPublicFeeds] = useState({})
  const [symbol, setSymbol] = useState('')
  const [source, setSource] = useState('')
  const [timeframe, setTimeframe] = useState('')
  const [limit, setLimit] = useState(1000)
  const [showVolume, setShowVolume] = useState(true)
  const [showSma, setShowSma] = useState(true)
  const [showEma, setShowEma] = useState(false)
  const [showBb, setShowBb] = useState(false)
  const [pane, setPane] = useState('rsi')
  const [tick, setTick] = useState(0)
  const [payload, setPayload] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [legend, setLegend] = useState(null)

  useEffect(() => {
    api.get('/api/charts/symbols')
      .then((data) => {
        const list = data?.symbols || []
        setSymbols(list)
        setPublicFeeds(data?.public_feeds || {})
        if (list.length && !symbol) {
          const preferred = list.find((item) => item.symbol === 'XAUUSD') || list.find((item) => item.coverage.length) || list[0]
          setSymbol(preferred.symbol)
        }
      })
      .catch((err) => setError(err.message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const querySymbol = useMemo(() => {
    const raw = symbol.trim()
    if (!raw) return ''
    if (symbols.some((item) => item.symbol === raw)) return raw
    return /^[A-Za-z0-9.=^_-]+$/.test(raw) ? raw.toUpperCase() : raw
  }, [symbol, symbols])
  const selected = useMemo(() => symbols.find((item) => item.symbol === querySymbol), [symbols, querySymbol])
  const isSynthetic = Boolean(selected?.synthetic)
  const storedSources = useMemo(() => [...new Set((selected?.coverage || []).map((item) => item.source))], [selected])
  const sources = useMemo(() => isSynthetic ? storedSources : ['live', ...storedSources], [isSynthetic, storedSources])
  const liveTimeframes = useMemo(() => {
    const preferred = ['M1', 'M5', 'M15', 'M30', 'H1', 'H2', 'H4', 'H6', 'H12', 'D1', 'W1', 'MN1']
    const supported = new Set(Object.values(publicFeeds).flat())
    return preferred.filter((item) => !supported.size || supported.has(item))
  }, [publicFeeds])
  const effectiveSource = sources.includes(source) ? source : (sources.includes('mt5') ? 'mt5' : sources[0] ?? '')
  const timeframes = useMemo(() => {
    if (effectiveSource === 'live') return liveTimeframes
    const coverage = (selected?.coverage || []).filter((item) => !effectiveSource || item.source === effectiveSource)
    return [...new Set(coverage.map((item) => item.timeframe))]
  }, [selected, effectiveSource, liveTimeframes])
  const effectiveTimeframe = timeframes.includes(timeframe) ? timeframe : (timeframes.includes('M15') ? 'M15' : timeframes[0] ?? '')

  useEffect(() => {
    if (!querySymbol || !effectiveTimeframe) return undefined
    let live = true
    const query = `/api/charts/bars?symbol=${encodeURIComponent(querySymbol)}&timeframe=${encodeURIComponent(effectiveTimeframe)}&limit=${limit}${effectiveSource ? `&source=${encodeURIComponent(effectiveSource)}` : ''}`
    Promise.resolve().then(() => { if (live) setLoading(true) })
    api.get(query)
      .then((data) => { if (live) { setPayload(data); setError('') } })
      .catch((err) => { if (live) { setPayload(null); setError(err.message) } })
      .finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [querySymbol, effectiveSource, effectiveTimeframe, limit, tick])

  useEffect(() => {
    if (!containerRef.current) return undefined
    const dark = renderedColorScheme === 'dark'
    const chart = createChart(containerRef.current, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: dark ? '#c9d4e0' : '#3d4753',
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: dark ? 'rgba(120,140,160,0.12)' : 'rgba(60,80,100,0.10)' },
        horzLines: { color: dark ? 'rgba(120,140,160,0.12)' : 'rgba(60,80,100,0.10)' },
      },
      timeScale: { timeVisible: true, secondsVisible: false, borderColor: dark ? '#33404e' : '#d3dae2' },
      rightPriceScale: { borderColor: dark ? '#33404e' : '#d3dae2' },
      crosshair: { mode: 0 },
    })
    const onCrosshair = (param) => {
      const bar = param?.time != null ? barsRef.current.get(param.time) : null
      setLegend(bar || null)
    }
    chart.subscribeCrosshairMove(onCrosshair)
    chartRef.current = chart
    return () => { chart.unsubscribeCrosshairMove(onCrosshair); chart.remove(); chartRef.current = null }
  }, [renderedColorScheme])

  const bars = useMemo(() => payload?.bars || [], [payload])
  const atr14 = useMemo(() => atr(bars, 14), [bars])

  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    for (const series of seriesRef.current) {
      try { chart.removeSeries(series) } catch { /* series already removed */ }
    }
    seriesRef.current = []
    barsRef.current = new Map(bars.map((bar) => [barTime(bar.timestamp), bar]))
    const track = (series) => { seriesRef.current.push(series); return series }
    const candle = track(chart.addSeries(CandlestickSeries, {
      upColor: '#2ea06e', downColor: '#d4536b', borderVisible: false,
      wickUpColor: '#2ea06e', wickDownColor: '#d4536b',
    }))
    candle.setData(bars.map((bar) => ({
      time: barTime(bar.timestamp), open: bar.open, high: bar.high, low: bar.low, close: bar.close,
    })))
    if (showVolume) {
      const volume = track(chart.addSeries(HistogramSeries, {
        priceFormat: { type: 'volume' }, priceScaleId: 'volume',
      }))
      volume.priceScale().applyOptions({ scaleMargins: { top: 0.85, bottom: 0 } })
      volume.setData(bars.map((bar) => ({
        time: barTime(bar.timestamp),
        value: bar.tick_volume ?? bar.volume ?? 0,
        color: bar.close >= bar.open ? 'rgba(46,160,110,0.35)' : 'rgba(212,83,107,0.35)',
      })))
    }
    if (showSma && bars.length >= 20) {
      track(chart.addSeries(LineSeries, { color: '#f0a24a', lineWidth: 1, priceLineVisible: false, lastValueVisible: false }))
        .setData(sma(bars, 20))
    }
    if (showEma && bars.length >= 50) {
      track(chart.addSeries(LineSeries, { color: '#4a90f0', lineWidth: 1, priceLineVisible: false, lastValueVisible: false }))
        .setData(ema(bars, 50))
    }
    if (showBb && bars.length >= 20) {
      const bands = bollinger(bars, 20, 2)
      const bandStyle = { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }
      track(chart.addSeries(LineSeries, { color: 'rgba(120,140,200,0.6)', ...bandStyle })).setData(bands.upper)
      track(chart.addSeries(LineSeries, { color: 'rgba(120,140,200,0.45)', lineStyle: 2, ...bandStyle })).setData(bands.mid)
      track(chart.addSeries(LineSeries, { color: 'rgba(120,140,200,0.6)', ...bandStyle })).setData(bands.lower)
    }
    if (pane === 'rsi' && bars.length > 15) {
      const rsiSeries = track(chart.addSeries(LineSeries, {
        color: '#9a6cf0', lineWidth: 1, priceLineVisible: false,
        priceScaleId: 'rsi', lastValueVisible: true,
      }, 1))
      rsiSeries.priceScale().applyOptions({ scaleMargins: { top: 0.1, bottom: 0.1 } })
      rsiSeries.setData(rsi(bars, 14))
      rsiSeries.createPriceLine({ price: 70, color: '#d4536b', lineStyle: 2, lineWidth: 1, title: '70' })
      rsiSeries.createPriceLine({ price: 30, color: '#2ea06e', lineStyle: 2, lineWidth: 1, title: '30' })
      chart.panes()[1]?.setHeight(120)
    }
    if (pane === 'macd' && bars.length > 35) {
      const values = macd(bars)
      const hist = track(chart.addSeries(HistogramSeries, { priceScaleId: 'macd', lastValueVisible: false, priceLineVisible: false }, 1))
      hist.setData(values.histogram)
      const macdSeries = track(chart.addSeries(LineSeries, { color: '#4a90f0', lineWidth: 1, priceScaleId: 'macd', priceLineVisible: false, lastValueVisible: false }, 1))
      macdSeries.setData(values.macdLine)
      const signalSeries = track(chart.addSeries(LineSeries, { color: '#f0a24a', lineWidth: 1, priceScaleId: 'macd', priceLineVisible: false, lastValueVisible: false }, 1))
      signalSeries.setData(values.signalLine)
      const scale = hist.priceScale()
      scale.applyOptions({ scaleMargins: { top: 0.1, bottom: 0.1 } })
      chart.panes()[1]?.setHeight(120)
    }
    chart.timeScale().fitContent()
  }, [bars, showVolume, showSma, showEma, showBb, pane, renderedColorScheme])

  const last = bars[bars.length - 1]
  const prev = bars[bars.length - 2]
  const change = last && prev ? ((last.close - prev.close) / prev.close) * 100 : null
  const legendBar = legend || last
  const legendChange = legendBar && legendBar.close != null && legendBar.open
    ? ((legendBar.close - legendBar.open) / legendBar.open) * 100
    : null

  return (
    <section className="panel wide charts-panel" aria-label="Charts">
      <div className="panel-header">
        <div>
          <h2>Charts</h2>
          <p>{selected?.synthetic ? `${selected.provider} ${selected.family} (24/7 synthetic)` : 'Stored broker bars or live public feed'}</p>
        </div>
      </div>

      <div className="charts-bar">
        <select
          className="chart-symbol-select"
          value={QUICK_SYMBOLS.includes(querySymbol) ? querySymbol : ''}
          onChange={(e) => setSymbol(e.target.value)}
          aria-label="Instrument"
        >
          <option value="" disabled>Instrument…</option>
          {QUICK_SYMBOLS.map((item) => <option key={item} value={item}>{item}</option>)}
        </select>
        <input
          className="chart-symbol-input"
          list="chart-symbols"
          value={symbol}
          onChange={(e) => setSymbol(e.target.value)}
          placeholder="Symbol…"
          aria-label="Symbol"
        />
        <datalist id="chart-symbols">
          {symbols.map((item) => (
            <option key={item.symbol} value={item.symbol}>
              {item.synthetic ? `${item.provider} synthetic` : ''}{item.coverage.length === 0 ? ' — no bars' : ''}
            </option>
          ))}
        </datalist>
        <select value={effectiveSource} onChange={(e) => setSource(e.target.value)} disabled={!sources.length} aria-label="Source">
          {sources.map((item) => <option key={item} value={item}>{item === 'live' ? 'live · public feed' : item}</option>)}
        </select>
        <select value={effectiveTimeframe} onChange={(e) => setTimeframe(e.target.value)} disabled={!timeframes.length} aria-label="Timeframe">
          {timeframes.map((item) => <option key={item} value={item}>{item}</option>)}
        </select>
        <select value={limit} onChange={(e) => setLimit(Number(e.target.value))} aria-label="Bar count">
          {LIMITS.map((item) => <option key={item} value={item}>{item}</option>)}
        </select>
        <button type="button" className="chart-icon-btn" onClick={() => setTick((t) => t + 1)} disabled={loading} title="Refresh" aria-label="Refresh data">⟳</button>
        <span className="charts-sep" aria-hidden="true" />
        <button type="button" className={`chart-chip${showVolume ? ' active' : ''}`} aria-pressed={showVolume} onClick={() => setShowVolume((v) => !v)}>Vol</button>
        <button type="button" className={`chart-chip${showSma ? ' active' : ''}`} aria-pressed={showSma} onClick={() => setShowSma((v) => !v)}>SMA</button>
        <button type="button" className={`chart-chip${showEma ? ' active' : ''}`} aria-pressed={showEma} onClick={() => setShowEma((v) => !v)}>EMA</button>
        <button type="button" className={`chart-chip${showBb ? ' active' : ''}`} aria-pressed={showBb} onClick={() => setShowBb((v) => !v)}>BB</button>
        <select value={pane} onChange={(e) => setPane(e.target.value)} aria-label="Indicator pane">
          {PANES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
      </div>

      {error && <p className="muted-text" role="alert">{error}</p>}
      {isSynthetic && (
        <p className="muted-text">{querySymbol} is a broker-issued synthetic — no public feed exists; chart it from imported terminal bars.</p>
      )}
      {!isSynthetic && selected && selected.coverage.length === 0 && (
        <p className="muted-text">No stored bars for {selected.symbol} — use the live public feed or import terminal bars.</p>
      )}

      <div className="chart-canvas-wrap">
        <div ref={containerRef} className="chart-canvas" role="img" aria-label={`${querySymbol} ${effectiveTimeframe} candlestick chart`} />
        {legendBar && (
          <div className="chart-legend" aria-hidden="true">
            <strong>{querySymbol} · {effectiveTimeframe}</strong>
            <span>O <b>{fmt(legendBar.open)}</b></span>
            <span>H <b>{fmt(legendBar.high)}</b></span>
            <span>L <b>{fmt(legendBar.low)}</b></span>
            <span>C <b className={legendChange != null && legendChange < 0 ? 'neg' : 'pos'}>{fmt(legendBar.close)}</b></span>
            <span>Δ <b className={legendChange != null && legendChange < 0 ? 'neg' : 'pos'}>{legendChange == null ? '—' : `${legendChange >= 0 ? '+' : ''}${fmt(legendChange, 2)}%`}</b></span>
          </div>
        )}
      </div>

      <div className="metric-strip" role="group" aria-label="Latest bar">
        <span>Close <strong>{last ? fmt(last.close) : '—'}</strong></span>
        <span>Δ bar <strong>{change === null ? '—' : `${change >= 0 ? '+' : ''}${fmt(change, 3)}%`}</strong></span>
        <span>ATR 14 <strong>{atr14 == null ? '—' : fmt(atr14)}</strong></span>
        <span>Spread <strong>{last?.spread_price != null ? fmt(last.spread_price) : last?.spread_points != null ? `${fmt(last.spread_points, 1)} pts` : '—'}</strong></span>
        <span>Bars <strong>{bars.length}</strong></span>
        <span>Range <strong>{bars.length ? `${bars[0].timestamp.slice(0, 10)} → ${last.timestamp.slice(0, 10)}` : '—'}</strong></span>
      </div>
    </section>
  )
}
