import { Children, cloneElement, isValidElement, useCallback, useEffect, useId, useRef, useState } from 'react'
import versionInfo from '../version.json'
import { api } from './lib/api'
import { AUTONOMY_LEVEL_OPTIONS, normalizeAutonomyLevel } from './lib/autonomy'
import { useColorScheme } from './lib/useColorScheme'
import AutonomousTradingControl from './components/AutonomousTradingControl'
import ChartsPage from './components/ChartsPage'
import MLKnowledgeHub from './components/MLKnowledgeHub'
import MT5LinkPage from './components/MT5LinkPage'
import ProfileMenu from './components/ProfileMenu'
import TradingPage from './components/TradingPage'
import './App.css'

const emptyAccount = {
  label: '',
  login: '',
  server: '',
  environment: 'demo',
  broker_type: 'auto',
  terminal_label: 'primary',
  terminal_path: 'C:\\Program Files\\MetaTrader 5\\terminal64.exe',
  data_path: 'C:\\Program Files\\MetaTrader 5',
  mcp_url: 'http://127.0.0.1:22346/mcp',
  mcp_api_key: '',
  password: '',
  autostart: false,
  notes: '',
}

const EXECUTION_TIMEFRAMES = ['M1', 'M5', 'M15', 'M30', 'H1', 'H2', 'H4', 'H6', 'H12', 'D1', 'W1', 'MN1']
const RESEARCH_TIMEFRAMES = ['M1', 'M5', 'M15', 'M30', 'H1', 'H2', 'H4', 'H6', 'H12', 'D1', 'D3', 'W1', 'D14', 'D30', 'MN1', 'MN3', 'MN6']
const MODEL_REVIEW_ACTIONS = {
  'promote-shadow-champion': 'Promote shadow champion',
  reject: 'Reject artifact',
  retire: 'Retire artifact',
  'reset-to-challenger': 'Reset to challenger',
}
const AUTONOMY_LEVEL_HINT = 'A graduated trust ladder. Analysis only computes and records the ML signal without trading. Analysis & signal adds an advisory direction filter on the EA\'s own setups when fresh validated analysis exists. Semi-autonomous gates entries on validated ML evidence at half the configured risk. Guided autonomy fully gates entries on the shadow-champion artifact. Full autonomy hands the app power of attorney: it makes and applies its own decisions from the calendar, market state, and account risk on its own schedule while the EA executes inside the hard risk limits.'

const emptyBot = {
  account_id: '',
  name: 'Adaptive Gold + Synthetics',
  symbols: 'XAUUSD, Volatility 75 Index',
  timeframe: 'M15',
  strategy_mode: 'adaptive',
  autonomy_level: 'guided-autonomous',
  atr_stop_mult: 0,
  atr_target_mult: 0,
  max_risk_percent: 0.5,
  max_daily_loss_percent: 2,
  max_drawdown_percent: 6,
  float_shield_percent: 1.5,
  micro_scalp_ack: false,
  max_positions: 2,
  max_spread_points: 350,
  max_position_hold_hours: 4320,
}

const navigation = [
  { id: 'overview', label: 'Dashboard', hint: 'System state' },
  { id: 'trading', label: 'Trading', hint: 'Manual control' },
  { id: 'charts', label: 'Charts', hint: 'Market analysis' },
  { id: 'revenue', label: 'Revenue Analytics', hint: 'Equity & P&L' },
  { id: 'trades', label: 'Trades', hint: 'Results & money' },
  { id: 'accounts', label: 'Accounts', hint: 'Terminal access' },
  { id: 'mt5link', label: 'MT5 Link', hint: 'Terminal bridge' },
  { id: 'bots', label: 'Bots', hint: 'Execution control' },
  { id: 'ai', label: 'AI Governor', hint: 'Market context' },
  { id: 'chat', label: 'AI Chat', hint: 'Assistant & actions' },
  { id: 'events', label: 'Event Trading', hint: 'Manual NFP approval' },
  { id: 'training', label: 'ML Training', hint: 'Data & validation' },
  { id: 'risk', label: 'Risk', hint: 'Limits & kill switch' },
  { id: 'backtests', label: 'Backtests', hint: 'Compile & validate' },
  { id: 'broker', label: 'Broker Data', hint: 'Costs & history audit' },
  { id: 'logs', label: 'Logs', hint: 'Control events' },
]

const quickNavigation = ['trading', 'bots', 'overview', 'chat']
  .map((id) => navigation.find((item) => item.id === id))
  .filter(Boolean)

const pageCopy = {
  overview: {
    eyebrow: 'Operations',
    title: 'Dashboard',
    description: 'Terminal connectivity, execution readiness, and current control-plane state.',
  },
  trading: {
    eyebrow: 'Manual Intervention',
    title: 'Trading',
    description: 'Open, modify, and close positions and orders directly through the terminal.',
  },
  charts: {
    eyebrow: 'Market Analysis',
    title: 'Charts',
    description: 'Candlestick analysis with volume, moving averages, and RSI over stored broker bars or the live public feed.',
  },
  revenue: {
    eyebrow: 'Performance',
    title: 'Revenue Analytics',
    description: 'Observed equity movement, floating P&L, drawdown, and terminal snapshot history.',
  },
  trades: {
    eyebrow: 'Trade History',
    title: 'Trade Report',
    description: 'Trades taken, their results, and the money won, lost, or spent on trading costs.',
  },
  accounts: {
    eyebrow: 'Infrastructure',
    title: 'Accounts',
    description: 'Configure MetaTrader 5 terminal links and verify MCP connectivity before automation.',
  },
  mt5link: {
    eyebrow: 'Terminal Bridge',
    title: 'MT5 Link',
    description: 'Familiarize the terminal with the app: setup checklist, live fingerprint, and reconciliation between dashboard state and MetaTrader 5.',
  },
  bots: {
    eyebrow: 'Execution',
    title: 'Bots',
    description: 'Create guarded strategy profiles, assign accounts, and control runtime state.',
  },
  ai: {
    eyebrow: 'Decision Support',
    title: 'AI Governor',
    description: 'Evaluate market context and apply bounded bias or risk adjustments to running bots.',
  },
  chat: {
    eyebrow: 'Assistant',
    title: 'AI Chat',
    description: 'Chat with the configured AI model about anything — analyse markets, inspect positions, and approve or reject the actions it proposes.',
  },
  events: {
    eyebrow: 'High-Impact Events',
    title: 'Event Trading',
    description: 'Review NFP and other volatile USD events, then either explicitly approve one event or manually opt in through bot configuration.',
  },
  training: {
    eyebrow: 'Research',
    title: 'ML Training',
    description: 'Ingest free public market, macro, positioning, and calendar data; train leakage-aware research models; inspect validation evidence.',
  },
  risk: {
    eyebrow: 'Controls',
    title: 'Risk',
    description: 'Review hard limits, recent control events, and the global execution kill switch.',
  },
  backtests: {
    eyebrow: 'Validation',
    title: 'Backtests',
    description: 'Compile the expert advisor and run traceable Strategy Tester jobs.',
  },
  broker: {
    eyebrow: 'Broker Intelligence',
    title: 'Broker Data',
    description: 'Import read-only MT5 audits of broker history depth, spread quality, sessions, contract limits, and observed commission.',
  },
  logs: {
    eyebrow: 'Audit Trail',
    title: 'Logs',
    description: 'Inspect control-plane, execution, and risk events in chronological order.',
  },
}

const timeFormatter = new Intl.DateTimeFormat(undefined, {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
})

const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'short',
})

const accountMoneyFormatter = new Intl.NumberFormat(undefined, {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

const percentFormatter = new Intl.NumberFormat(undefined, {
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
})

const axisMoneyFormatters = {
  0: new Intl.NumberFormat(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 }),
  1: new Intl.NumberFormat(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 }),
  2: new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
}

function numericValue(value) {
  if (value === null || value === undefined || value === '') return null
  const numeric = Number(value)
  return Number.isFinite(numeric) ? numeric : null
}

function formatAccountMoney(value) {
  const numeric = numericValue(value)
  return numeric === null ? '—' : accountMoneyFormatter.format(numeric)
}

function formatSignedAccountMoney(value) {
  const numeric = numericValue(value)
  if (numeric === null) return '—'
  return `${numeric > 0 ? '+' : ''}${accountMoneyFormatter.format(numeric)}`
}

function formatPercent(value, signed = false) {
  const numeric = numericValue(value)
  if (numeric === null) return '—'
  return `${signed && numeric > 0 ? '+' : ''}${percentFormatter.format(numeric)}%`
}

function formatNumber(value, digits = 2) {
  const numeric = numericValue(value)
  if (numeric === null) return '—'
  return numeric.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: digits })
}

function formatOutcomeGateCurrent(key, value) {
  const numeric = numericValue(value)
  if (numeric !== null) {
    return key.includes('lineage') ? formatPercent(numeric * 100) : formatNumber(numeric, 0)
  }
  if (value && typeof value === 'object' && value.incomplete_excluded !== undefined) {
    return `${formatNumber(value.incomplete_excluded, 0)} excluded`
  }
  return 'enforced'
}

function formatOutcomeGateRequired(key, value) {
  const numeric = numericValue(value)
  if (numeric !== null) {
    return key.includes('lineage') ? formatPercent(numeric * 100) : formatNumber(numeric, 0)
  }
  return typeof value === 'string' ? value : 'required'
}

function formatReturnBps(value) {
  const numeric = numericValue(value)
  if (numeric === null) return '—'
  return `${numeric > 0 ? '+' : ''}${(numeric * 10000).toFixed(1)} bp`
}

function formatHoldHours(value) {
  const hours = numericValue(value)
  if (hours === null) return '—'
  if (hours >= 2160) return `${hours % 720 === 0 ? hours / 720 : (hours / 720).toFixed(1)}mo (${hours}h)`
  if (hours >= 24) return `${hours % 24 === 0 ? hours / 24 : (hours / 24).toFixed(1)}d (${hours}h)`
  return `${hours}h`
}

function formatAxisMoney(value, range) {
  const digits = range >= 10 ? 0 : range >= 1 ? 1 : 2
  return axisMoneyFormatters[digits].format(value)
}

function signedTone(value) {
  const numeric = numericValue(value)
  if (numeric === null || numeric === 0) return 'neutral'
  return numeric > 0 ? 'good' : 'bad'
}

function formatPositionsDetail(value) {
  const count = numericValue(value)
  if (count === null) return 'Open positions unavailable'
  return `${count} open ${count === 1 ? 'position' : 'positions'} included`
}

function tabFromLocation() {
  const requested = new URLSearchParams(window.location.search).get('tab')
  return navigation.some((item) => item.id === requested) ? requested : 'overview'
}

function SunIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
    </svg>
  )
}

function MoonIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M20 13.6A8 8 0 0 1 10.4 4 8 8 0 1 0 20 13.6z" />
    </svg>
  )
}

function ChatBubbleIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z" />
      <path d="M8 10h8M8 14h5" />
    </svg>
  )
}

function ThemeToggle() {
  const { renderedColorScheme, toggleColorScheme } = useColorScheme()
  const targetScheme = renderedColorScheme === 'dark' ? 'light' : 'dark'

  return (
    <button type="button" className="theme-toggle" aria-label={`Switch to ${targetScheme} theme`} title={`Switch to ${targetScheme} theme`} onClick={toggleColorScheme}>
      {targetScheme === 'light' ? <SunIcon /> : <MoonIcon />}
      <span className="theme-toggle-label">{targetScheme === 'light' ? 'Light' : 'Dark'}</span>
    </button>
  )
}

function Pill({ children, tone = 'neutral' }) {
  return <span className={`pill pill-${tone}`}>{children}</span>
}

function Field({ label, children, hint, className = '' }) {
  const generatedId = useId()
  const hintId = useId()
  const childArray = Children.toArray(children)
  const controlIndex = childArray.findIndex((child) => isValidElement(child) && ['input', 'select', 'textarea'].includes(child.type))
  const control = controlIndex >= 0 ? childArray[controlIndex] : null
  const childProps = control?.props || {}
  const controlId = childProps.id || generatedId
  const describedBy = [childProps['aria-describedby'], hint ? hintId : null].filter(Boolean).join(' ') || undefined
  const renderedChildren = controlIndex >= 0
    ? childArray.map((child, index) => (index === controlIndex ? cloneElement(control, { id: controlId, 'aria-describedby': describedBy }) : child))
    : childArray

  return (
    <div className={`field${className ? ` ${className}` : ''}`}>
      <label className="field-label" htmlFor={controlId}>{label}</label>
      {renderedChildren}
      {hint ? <small id={hintId} className="field-hint">{hint}</small> : null}
    </div>
  )
}

function Card({ title, value, detail, tone = 'neutral' }) {
  return (
    <article className={`stat-card ${tone}`}>
      <span className="stat-label">{title}</span>
      <strong>{value}</strong>
      <small>{detail}</small>
    </article>
  )
}

function EmptyState({ title, children }) {
  return (
    <div className="empty-state">
      <strong>{title}</strong>
      <p>{children}</p>
    </div>
  )
}

function chatInlineSegments(text) {
  //--- minimal inline markdown: **bold** and `code`, returned as React-safe segments
  const segments = []
  const pattern = /(\*\*([^*]+)\*\*)|(`([^`]+)`)/g
  let lastIndex = 0
  let match
  let key = 0
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) segments.push(text.slice(lastIndex, match.index))
    if (match[2] !== undefined) segments.push(<strong key={key++}>{match[2]}</strong>)
    else segments.push(<code key={key++}>{match[4]}</code>)
    lastIndex = match.index + match[0].length
  }
  if (lastIndex < text.length) segments.push(text.slice(lastIndex))
  return segments
}

function ChatMarkdown({ text }) {
  const lines = String(text || '').split('\n')
  const blocks = []
  let listItems = []
  let key = 0
  const flushList = () => {
    if (listItems.length) {
      blocks.push(<ul key={key++}>{listItems}</ul>)
      listItems = []
    }
  }
  lines.forEach((line, index) => {
    const trimmed = line.trim()
    const bullet = /^[-*•]\s+/.test(trimmed) ? trimmed.replace(/^[-*•]\s+/, '') : null
    const numbered = /^\d+[.)]\s+/.test(trimmed) ? trimmed.replace(/^\d+[.)]\s+/, '') : null
    if (bullet !== null || numbered !== null) {
      listItems.push(<li key={`${index}`}>{chatInlineSegments(bullet ?? numbered)}</li>)
      return
    }
    flushList()
    if (!trimmed) {
      blocks.push(<div key={key++} className="chat-md-gap" />)
      return
    }
    blocks.push(<p key={key++}>{chatInlineSegments(trimmed)}</p>)
  })
  flushList()
  return <div className="chat-md">{blocks}</div>
}

function chatActionLabel(action) {
  const args = action.arguments || {}
  switch (action.tool_name) {
    case 'start_bot': return `Start bot #${args.bot_id ?? '?'}`
    case 'stop_bot': return `Stop bot #${args.bot_id ?? '?'}`
    case 'halt_bot': return `Halt bot #${args.bot_id ?? '?'} (kill switch)`
    case 'set_global_kill_switch': return args.enabled ? 'Engage the global kill switch' : 'Clear the global kill switch'
    case 'mt5_trade_send_market_order': {
      const side = args.side || args.type || args.direction || 'order'
      const volume = args.volume ?? args.lots ?? ''
      return `Send ${side} market order ${volume ? `${volume} ` : ''}${args.symbol || ''}`.trim()
    }
    case 'mt5_trade_close_single_position': return `Close position ticket ${args.ticket ?? args.position_ticket ?? '?'}`
    case 'mt5_trade_close_by_position': return 'Close two opposite positions (close-by)'
    case 'mt5_trade_modify_sl_tp': return `Modify stop loss / take profit on ${args.ticket ?? args.position_ticket ?? 'position'}`
    case 'mt5_trade_delete_order': return `Delete pending order ${args.ticket ?? args.order_ticket ?? '?'}`
    case 'mt5_trade_send_pending_order': return `Place pending order on ${args.symbol || 'symbol'}`
    default:
      return action.tool_name.replace(/^mt5_/, 'MT5: ').replace(/_/g, ' ')
  }
}

function chatActionTone(action) {
  if (action.status === 'executed') return 'good'
  if (action.status === 'failed') return 'bad'
  if (action.status === 'rejected') return 'muted'
  return 'warn'
}

function chatActionStatusLabel(action) {
  if (action.status === 'executed') return 'Executed'
  if (action.status === 'failed') return 'Failed'
  if (action.status === 'rejected') return 'Declined'
  return 'Needs approval'
}

function ChatActionCard({ action, resolving, onResolve }) {
  const [showDetails, setShowDetails] = useState(false)
  const resultError = action.result && typeof action.result === 'object'
    ? action.result.error || (action.result.result && action.result.result.error) || ''
    : ''
  return (
    <article className={`chat-action-card ${action.status}`}>
      <div className="chat-action-head">
        <strong>{chatActionLabel(action)}</strong>
        <Pill tone={chatActionTone(action)}>{chatActionStatusLabel(action)}</Pill>
      </div>
      <p className="chat-action-hint">
        {action.status === 'pending'
          ? 'Proposed by the assistant. It runs exactly as written, only if you approve it.'
          : action.status === 'executed'
            ? 'Approved and executed.'
            : action.status === 'failed'
              ? (resultError ? `Approved but refused: ${resultError}` : 'Approved but the operation failed.')
              : 'You declined this action; it never ran.'}
      </p>
      {(action.status === 'pending' || showDetails) && (
        <pre className="chat-action-args">{JSON.stringify(action.arguments, null, 1)}</pre>
      )}
      <div className="chat-action-controls">
        {action.status === 'pending' ? (
          <>
            <button type="button" className="primary" disabled={resolving === action.id} onClick={() => onResolve(action, true)}>{resolving === action.id ? 'Working…' : 'Approve'}</button>
            <button type="button" className="danger" disabled={resolving === action.id} onClick={() => onResolve(action, false)}>Decline</button>
          </>
        ) : (
          !showDetails && <button type="button" className="link-button" onClick={() => setShowDetails(true)}>Show details</button>
        )}
      </div>
    </article>
  )
}

function ChatConversation({
  compact = false,
  chatStatus,
  chatError,
  chatMessages,
  chatOrphanActions,
  chatSending,
  chatResolving,
  onResolveAction,
  chatInput,
  onInputChange,
  onSend,
  inputRef,
}) {
  const inputId = useId()
  const threadRef = useRef(null)

  useEffect(() => {
    const thread = threadRef.current
    if (thread) thread.scrollTop = thread.scrollHeight
  }, [chatMessages, chatOrphanActions, chatSending])

  return (
    <>
      {chatError && (
        <div className="error-banner" role="alert">
          <strong>Chat error</strong>
          <span>{chatError}</span>
        </div>
      )}

      <div className={`chat-thread${compact ? ' compact' : ''}`} ref={threadRef} aria-live="polite">
        {!chatMessages.length && !chatSending && (
          <div className="chat-welcome">
            <h3>Ask me anything</h3>
            <p>I am a general assistant inside this dashboard, with extra tools for your trading system. For example:</p>
            <ul>
              <li>“What is the current state of my bots and positions?”</li>
              <li>“Analyse XAUUSD on the H1 and explain the bias.”</li>
              {!compact && <li>“Close all losing positions” — I will prepare the exact actions for your approval.</li>}
              {!compact && <li>“Explain what a stop-loss sweep is.”</li>}
            </ul>
            <p className="muted-text">Trade and bot-control actions never run by themselves: each one appears as an approval card and executes only if you approve it.</p>
          </div>
        )}
        {chatMessages.map((message) => (
          <div key={message.id} className={`chat-message ${message.role}`}>
            <div className="chat-bubble">
              {message.content && (message.role === 'assistant' ? <ChatMarkdown text={message.content} /> : <p className="chat-user-text">{message.content}</p>)}
              {(message.actions || []).map((action) => (
                <ChatActionCard key={action.id} action={action} resolving={chatResolving} onResolve={onResolveAction} />
              ))}
            </div>
          </div>
        ))}
        {chatOrphanActions.map((action) => (
          <div key={`orphan-${action.id}`} className="chat-message assistant">
            <div className="chat-bubble">
              <ChatActionCard action={action} resolving={chatResolving} onResolve={onResolveAction} />
            </div>
          </div>
        ))}
        {chatSending && (
          <div className="chat-message assistant">
            <div className="chat-bubble chat-thinking"><span className="chat-dots" aria-hidden="true"><i /><i /><i /></span> Thinking…</div>
          </div>
        )}
      </div>

      <form className={`chat-composer${compact ? ' compact' : ''}`} onSubmit={(event) => { event.preventDefault(); onSend() }}>
        <label className="visually-hidden" htmlFor={inputId}>Message the assistant</label>
        <textarea
          id={inputId}
          ref={inputRef}
          name="chat-input"
          placeholder={chatStatus?.provider_configured ? 'Message the assistant… (Enter to send, Shift+Enter for a new line)' : 'Configure an AI provider on the AI Governor page first…'}
          value={chatInput}
          rows={2}
          onChange={(event) => onInputChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault()
              if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return
              onSend()
            }
          }}
        />
        <button type="submit" className="primary" disabled={chatSending || !chatInput.trim()}>{chatSending ? 'Sending…' : 'Send'}</button>
      </form>
    </>
  )
}

function reportFileUrl(reportId, name) {
  return `${api.base}/api/backtests/report/file?path=${encodeURIComponent(reportId)}&name=${encodeURIComponent(name)}`
}

function reportMetricLabel(key) {
  return key.replace(/_/g, ' ')
}

function ReportDetailTable({ entries, emptyLabel }) {
  if (!entries.length) return <p className="muted-text">{emptyLabel}</p>
  return (
    <div className="table-wrap report-detail-table-wrap">
      <table>
        <tbody>
          {entries.map(([key, value]) => (
            <tr key={key}>
              <th scope="row">{reportMetricLabel(key)}</th>
              <td data-label={reportMetricLabel(key)} translate="no">{value || '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ReportOrdersTable({ orders }) {
  if (!orders.length) return <p className="muted-text">No order rows were parsed from this report.</p>
  return (
    <div className="table-wrap deals-scroll">
      <table>
        <thead>
          <tr><th scope="col">Open Time</th><th scope="col">Order</th><th scope="col">Type</th><th scope="col">Volume</th><th scope="col">S/L</th><th scope="col">T/P</th><th scope="col">State</th><th scope="col">Comment</th></tr>
        </thead>
        <tbody>
          {orders.map((order) => (
            <tr key={order.order}>
              <td data-label="Open Time"><small translate="no">{order.open_time}</small></td>
              <td data-label="Order" translate="no">{order.order}</td>
              <td data-label="Type">{order.type}</td>
              <td data-label="Volume" translate="no">{order.volume}</td>
              <td data-label="S/L" translate="no">{order.sl || ''}</td>
              <td data-label="T/P" translate="no">{order.tp || ''}</td>
              <td data-label="State">{order.state}</td>
              <td data-label="Comment"><small translate="no">{order.comment}</small></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ReportDealsTable({ deals }) {
  if (!deals.length) return <p className="muted-text">No deal rows were parsed from this report.</p>
  return (
    <div className="table-wrap deals-scroll">
      <table>
        <thead>
          <tr><th scope="col">Time</th><th scope="col">Type</th><th scope="col">Dir</th><th scope="col">Volume</th><th scope="col">Price</th><th scope="col">Commission</th><th scope="col">Swap</th><th scope="col">Profit</th><th scope="col">Balance</th><th scope="col">Comment</th></tr>
        </thead>
        <tbody>
          {deals.map((deal) => (
            <tr key={deal.deal}>
              <td data-label="Time"><small translate="no">{deal.time}</small></td>
              <td data-label="Type">{deal.type}</td>
              <td data-label="Dir">{deal.direction || '—'}</td>
              <td data-label="Volume" translate="no">{deal.volume || ''}</td>
              <td data-label="Price" translate="no">{deal.price || ''}</td>
              <td data-label="Commission" translate="no">{deal.commission ? deal.commission.toFixed(2) : ''}</td>
              <td data-label="Swap" translate="no">{deal.swap ? deal.swap.toFixed(2) : ''}</td>
              <td data-label="Profit"><strong className={deal.profit > 0 ? 'profit-positive' : deal.profit < 0 ? 'profit-negative' : undefined}>{deal.profit !== 0 ? deal.profit.toFixed(2) : ''}</strong></td>
              <td data-label="Balance" translate="no">{deal.balance != null ? deal.balance.toFixed(2) : ''}</td>
              <td data-label="Comment"><small translate="no">{deal.comment}</small></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function LazyReportDisclosure({ title, count, defaultOpen = false, children }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <details open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{title} ({count})</summary>
      {open ? children : null}
    </details>
  )
}

function TesterReportDialog({ reportId, detail, error, dialogRef, onClose }) {
  if (!reportId) return null
  const closeDialog = () => dialogRef.current?.close()
  const images = detail?.images || []
  const logs = detail?.logs || []
  const settingsEntries = Object.entries(detail?.settings || {})
  const inputEntries = Object.entries(detail?.inputs || {})
  const metricEntries = Object.entries(detail?.metrics || {})

  return (
    <dialog ref={dialogRef} className="report-dialog" closedby="any" aria-labelledby="tester-report-dialog-title" onClose={onClose}>
      <div className="report-dialog-content">
        <div className="report-dialog-header">
          <div>
            <span className="eyebrow">Strategy Tester Report</span>
            <h1 id="tester-report-dialog-title" translate="no">{reportId}</h1>
            <p>{detail ? `${detail.symbol || 'Unknown symbol'} ${detail.timeframe || ''} · ${detail.date_from} → ${detail.date_to} · ${detail.settings.expert || 'unknown expert'}` : 'Loading verified report detail…'}</p>
          </div>
          <button type="button" className="dialog-close" autoFocus aria-label="Close report details" onClick={closeDialog}>×</button>
        </div>

        {!detail && !error && <p className="muted-text">Loading report detail…</p>}
        {error && <div className="error-banner dialog-error" role="alert"><strong>Report detail unavailable</strong><span>{error}</span></div>}

        {detail && (
          <>
            <div className="report-dialog-summary">
              <Pill tone={(detail.numeric.net_profit || 0) > 0 ? 'good' : (detail.numeric.net_profit || 0) < 0 ? 'bad' : 'muted'}>net {detail.metrics.net_profit || '—'}</Pill>
              <Pill>{detail.metrics.total_trades || '0'} trades</Pill>
              <Pill>{detail.metrics.total_deals || '0'} deals</Pill>
              <Pill tone="muted">{detail.settings.currency || 'account currency unknown'}</Pill>
            </div>

            <dl className="kv report-kv">
              <div><dt>Gross profit</dt><dd>{detail.metrics.gross_profit || '—'}</dd></div>
              <div><dt>Gross loss</dt><dd>{detail.metrics.gross_loss || '—'}</dd></div>
              <div><dt>Profit factor</dt><dd>{detail.metrics.profit_factor || '—'}</dd></div>
              <div><dt>Expected payoff</dt><dd>{detail.metrics.expected_payoff || '—'}</dd></div>
              <div><dt>Recovery factor</dt><dd>{detail.metrics.recovery_factor || '—'}</dd></div>
              <div><dt>Sharpe ratio</dt><dd>{detail.metrics.sharpe_ratio || '—'}</dd></div>
              <div><dt>Balance drawdown</dt><dd>{detail.metrics.dd_maximal || '—'}</dd></div>
              <div><dt>Equity drawdown</dt><dd>{detail.metrics.equity_dd_maximal || '—'}</dd></div>
              <div><dt>Profit trades</dt><dd>{detail.metrics.profit_trades || '—'}</dd></div>
              <div><dt>Loss trades</dt><dd>{detail.metrics.loss_trades || '—'}</dd></div>
              <div><dt>Largest win / loss</dt><dd>{detail.metrics.largest_profit_trade || '—'} / {detail.metrics.largest_loss_trade || '—'}</dd></div>
              <div><dt>Average win / loss</dt><dd>{detail.metrics.avg_profit_trade || '—'} / {detail.metrics.avg_loss_trade || '—'}</dd></div>
            </dl>

            {images.length > 0 && (
              <section className="report-section" aria-label="Report charts">
                <h2>Charts</h2>
                <div className="report-image-grid">
                  {images.map((name) => (
                    <figure key={name}>
                      <img src={reportFileUrl(detail.id, name)} alt={`${name} chart for ${detail.id}`} loading="lazy" />
                      <figcaption translate="no">{name}</figcaption>
                    </figure>
                  ))}
                </div>
              </section>
            )}

            <div className="report-detail-grid">
              <section className="report-section" aria-label="Tester settings">
                <h2>Settings</h2>
                <ReportDetailTable entries={settingsEntries} emptyLabel="No settings were parsed from this report." />
              </section>
              <section className="report-section" aria-label="Expert advisor inputs">
                <h2>EA Inputs</h2>
                <ReportDetailTable entries={inputEntries} emptyLabel="No EA inputs were parsed from this report." />
              </section>
            </div>

            <section className="report-section" aria-label="All parsed result metrics">
              <h2>All Parsed Metrics</h2>
              <ReportDetailTable entries={metricEntries} emptyLabel="No result metrics were parsed from this report." />
            </section>

            <section className="report-section" aria-label="Order history">
              <LazyReportDisclosure title="Orders" count={detail.order_count ?? detail.orders?.length ?? 0} defaultOpen={(detail.orders || []).length <= 200}>
                <ReportOrdersTable orders={detail.orders || []} />
              </LazyReportDisclosure>
            </section>

            <section className="report-section" aria-label="Deal history">
              <LazyReportDisclosure title="Deals" count={detail.deal_count ?? detail.deals?.length ?? 0} defaultOpen={(detail.deals || []).length <= 200}>
                <ReportDealsTable deals={detail.deals || []} />
              </LazyReportDisclosure>
            </section>

            {logs.length > 0 && (
              <section className="report-section" aria-label="Report logs">
                <h2>Logs</h2>
                <div className="button-row report-log-links">
                  {logs.map((name) => <a key={name} href={reportFileUrl(detail.id, name)} target="_blank" rel="noopener noreferrer" translate="no">{name}</a>)}
                </div>
              </section>
            )}
          </>
        )}
      </div>
    </dialog>
  )
}

function EquityChart({ series }) {
  const points = series
    .map((point, index) => ({
      timestamp: point.timestamp || `Snapshot ${index + 1}`,
      equity: numericValue(point.equity),
    }))
    .filter((point) => point.equity !== null)
    .map((point, index) => ({ ...point, index }))

  if (points.length < 2) return null

  const width = 760
  const height = 260
  const padding = { top: 18, right: 20, bottom: 34, left: 76 }
  const values = points.map((point) => point.equity)
  const dataMin = Math.min(...values)
  const dataMax = Math.max(...values)
  const spread = dataMax - dataMin || Math.max(Math.abs(dataMax) * 0.01, 1)
  const min = dataMin - spread * 0.12
  const max = dataMax + spread * 0.12
  const chartWidth = width - padding.left - padding.right
  const chartHeight = height - padding.top - padding.bottom
  const xFor = (index) => padding.left + (index / (points.length - 1)) * chartWidth
  const yFor = (value) => padding.top + ((max - value) / (max - min)) * chartHeight
  const coordinates = points.map((point) => [xFor(point.index), yFor(point.equity)])
  const linePath = coordinates.map(([x, y], index) => `${index === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
  const baseline = height - padding.bottom
  const areaPath = `${linePath} L${coordinates[coordinates.length - 1][0].toFixed(1)},${baseline} L${coordinates[0][0].toFixed(1)},${baseline} Z`
  const ticks = Array.from({ length: 4 }, (_, index) => min + ((max - min) * index) / 3)
  const first = points[0]
  const latest = points[points.length - 1]
  const change = latest.equity - first.equity
  const chartDescription = `Equity moved from ${formatAccountMoney(first.equity)} to ${formatAccountMoney(latest.equity)} across ${points.length} stored snapshots, a change of ${formatSignedAccountMoney(change)}.`

  return (
    <figure className="equity-chart">
      <div className="chart-scroll">
        <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-labelledby="equity-chart-title equity-chart-description">
          <title id="equity-chart-title">Observed equity curve</title>
          <desc id="equity-chart-description">{chartDescription}</desc>
          {ticks.map((tick) => {
            const y = yFor(tick)
            return (
              <g key={tick}>
                <line className="equity-grid-line" x1={padding.left} x2={width - padding.right} y1={y} y2={y} />
                <text className="equity-tick" x={padding.left - 10} y={y + 4} textAnchor="end">{formatAxisMoney(tick, max - min)}</text>
              </g>
            )
          })}
          <line className="equity-axis" x1={padding.left} x2={width - padding.right} y1={baseline} y2={baseline} />
          <path className="equity-area" d={areaPath} />
          <path className="equity-line" d={linePath} />
          <circle className="equity-point" cx={coordinates[0][0]} cy={coordinates[0][1]} r="4" />
          <circle className="equity-point equity-point-latest" cx={coordinates[coordinates.length - 1][0]} cy={coordinates[coordinates.length - 1][1]} r="4.5" />
        </svg>
      </div>
      <figcaption>
        <span>First <strong translate="no">{first.timestamp}</strong></span>
        <span>Latest <strong translate="no">{latest.timestamp}</strong></span>
      </figcaption>
    </figure>
  )
}

function BrandMark() {
  return (
    <svg viewBox="0 0 40 40" fill="none" aria-hidden="true">
      <path d="M10 6v6M10 29v5M20 4v5M20 31v5M30 8v6M30 28v4" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
      <rect x="7" y="12" width="6" height="17" rx="1.4" fill="currentColor" />
      <rect x="17" y="9" width="6" height="22" rx="1.4" fill="currentColor" opacity="0.82" />
      <rect x="27" y="14" width="6" height="14" rx="1.4" fill="currentColor" opacity="0.64" />
    </svg>
  )
}

function NavIcon({ id }) {
  const icons = {
    overview: (
      <>
        <rect x="4" y="4" width="6" height="6" rx="1" />
        <rect x="14" y="4" width="6" height="6" rx="1" />
        <rect x="4" y="14" width="6" height="6" rx="1" />
        <rect x="14" y="14" width="6" height="6" rx="1" />
      </>
    ),
    trading: (
      <>
        <path d="M7 4v2M7 18v2M12 3v2M12 19v2M17 5v2M17 17v2" />
        <rect x="5.5" y="6" width="3" height="12" rx="0.6" />
        <rect x="10.5" y="5" width="3" height="14" rx="0.6" />
        <rect x="15.5" y="7" width="3" height="10" rx="0.6" />
      </>
    ),
    revenue: (
      <>
        <path d="M4 19h16" />
        <path d="M5 15l4-4 3 3 6-7" />
        <path d="M15 7h3v3" />
      </>
    ),
    trades: (
      <>
        <path d="M7 7h11m-3-3 3 3-3 3" />
        <path d="M17 17H6m3-3-3 3 3 3" />
      </>
    ),
    accounts: (
      <>
        <circle cx="12" cy="8" r="3.5" />
        <path d="M5 20a7 7 0 0 1 14 0" />
      </>
    ),
    mt5link: (
      <>
        <path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1.5 1.5" />
        <path d="M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1.5-1.5" />
      </>
    ),
    bots: (
      <>
        <rect x="6" y="6" width="12" height="12" rx="2" />
        <path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4" />
      </>
    ),
    ai: (
      <>
        <path d="M12 3l1.7 5.1L19 10l-5.3 1.9L12 17l-1.7-5.1L5 10l5.3-1.9L12 3z" />
        <path d="M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2z" />
      </>
    ),
    chat: (
      <>
        <path d="M4 6a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H9l-5 4V6z" />
        <path d="M8 8h8M8 12h5" />
      </>
    ),
    events: (
      <>
        <rect x="4" y="5" width="16" height="15" rx="2" />
        <path d="M8 3v4M16 3v4M4 10h16" />
        <path d="M13 11l-3 4h2.5l-1.5 4 4-5h-2.5l1.5-3z" />
      </>
    ),
    training: (
      <>
        <path d="M4 18V6" />
        <path d="M4 18h16" />
        <path d="M7 14l3-3 3 2 5-6" />
        <path d="M15 7h3v3" />
      </>
    ),
    risk: (
      <>
        <path d="M12 3l7 3v5c0 4.5-2.9 8.4-7 10-4.1-1.6-7-5.5-7-10V6l7-3z" />
        <path d="M12 8v5M12 16h.01" />
      </>
    ),
    charts: (
      <>
        <path d="M8 5v3M8 16v3" />
        <rect x="6" y="8" width="4" height="8" rx="1" />
        <path d="M16 3v4M16 15v4" />
        <rect x="14" y="7" width="4" height="8" rx="1" />
      </>
    ),
    backtests: (
      <>
        <path d="M4 19h16" />
        <path d="M7 16v-5M12 16V7M17 16v-8" />
      </>
    ),
    broker: (
      <>
        <path d="M4 7h16M4 12h16M4 17h16" />
        <path d="M8 7v10M16 7v10" />
      </>
    ),
    logs: (
      <>
        <path d="M6 4h12M6 9h12M6 14h8M6 19h10" />
      </>
    ),
  }

  return (
    <svg className="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {icons[id]}
    </svg>
  )
}

function toneForGate(reason) {
  const normalized = String(reason || '').toLowerCase()
  if (normalized.includes('accepted')) return 'good'
  if (normalized.includes('kill switch') || normalized.includes('disabled')) return 'bad'
  if (normalized.includes('reject') || normalized.includes('failed') || normalized.includes('exhausted') || normalized.includes('blackout') || normalized.includes('spread')) return 'warn'
  return 'neutral'
}

function toneForStatus(status) {
  if (status === true || ['running', 'mcp-connected', 'connected', 'online', 'available'].includes(status)) return 'good'
  if (['halted', 'mcp-error', 'critical', 'failed', 'offline'].includes(status)) return 'bad'
  if (status === false || ['stopped', 'paused'].includes(status)) return 'muted'
  return 'warn'
}

function eaBridgeState(bot) {
  const runtime = bot.runtime
  if (!runtime || bot.status !== 'running') return null
  if (!runtime.ea_connected) return { tone: 'bad', text: 'EA offline' }
  if (runtime.acknowledged === true) return { tone: 'good', text: 'EA confirmed' }
  if (runtime.acknowledged === false) return { tone: 'warn', text: 'awaiting EA ack' }
  return { tone: 'neutral', text: 'EA connected' }
}

function formatTimestamp(value) {
  return value ? timeFormatter.format(value) : 'not yet'
}

function formatEventTime(value) {
  if (!value) return 'Unknown time'
  const normalized = typeof value === 'string' && !value.includes('T') ? value.replace(' ', 'T') : value
  const date = new Date(normalized)
  return Number.isNaN(date.getTime()) ? value : dateTimeFormatter.format(date)
}

function volatileEventKey(item) {
  return item ? `${item.source}|${item.event_id}` : ''
}

function splitVolatileEventKey(key) {
  const separator = String(key || '').indexOf('|')
  if (separator < 0) return { source: '', event_id: '' }
  return { source: key.slice(0, separator), event_id: key.slice(separator + 1) }
}

function App() {
  const menuButtonRef = useRef(null)
  const closeButtonRef = useRef(null)
  const confirmDialogRef = useRef(null)
  const confirmCancelRef = useRef(null)
  const confirmationReturnFocusRef = useRef(null)
  const reportDialogRef = useRef(null)
  const reportRequestRef = useRef(0)
  const mainRef = useRef(null)
  const [tab, setTab] = useState(tabFromLocation)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [desktopLayout, setDesktopLayout] = useState(() => window.matchMedia('(min-width: 1181px)').matches)
  const [paused, setPaused] = useState(false)
  const [refreshIntervalMs, setRefreshIntervalMs] = useState(() => {
    try {
      const stored = Number(window.localStorage.getItem('moneymore_refresh_interval_ms'))
      return [5000, 10000, 30000, 60000].includes(stored) ? stored : 10000
    } catch {
      return 10000
    }
  })
  const [noticeHovered, setNoticeHovered] = useState(false)
  const handleRefreshIntervalChange = useCallback((ms) => {
    try {
      window.localStorage.setItem('moneymore_refresh_interval_ms', String(ms))
    } catch { /* storage unavailable */ }
    setRefreshIntervalMs(ms)
  }, [])
  const [confirmation, setConfirmation] = useState(null)
  const [health, setHealth] = useState(null)
  const [accounts, setAccounts] = useState([])
  const [bots, setBots] = useState([])
  const [autonomy, setAutonomy] = useState(null)
  const [decisions, setDecisions] = useState([])
  const [events, setEvents] = useState([])
  const [risk, setRisk] = useState(null)
  const [mt5, setMt5] = useState(null)
  const [eaStatus, setEaStatus] = useState(null)
  const [revenueAnalytics, setRevenueAnalytics] = useState(null)
  const [error, setError] = useState('')
  const [needsToken, setNeedsToken] = useState(false)
  const [tokenInput, setTokenInput] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [lastUpdated, setLastUpdated] = useState(null)
  const [accountForm, setAccountForm] = useState(emptyAccount)
  const [botForm, setBotForm] = useState(emptyBot)
  const [horizonPresets, setHorizonPresets] = useState([])
  const [holdingHorizon, setHoldingHorizon] = useState('custom')
  const [catastrophicOverrideForm, setCatastrophicOverrideForm] = useState({ reason: '', hours: 4 })
  const [aiForm, setAiForm] = useState({ bot_id: '', symbol: 'XAUUSD', timeframe: 'M15', context: '', apply: false, autonomy_level: '' })
  const [aiStatus, setAiStatus] = useState(null)
  const [aiProviders, setAiProviders] = useState([])
  const [aiScorecard, setAiScorecard] = useState([])
  const [aiConfigForm, setAiConfigForm] = useState({ provider: 'xai', model: '', base_url: '', api_key: '' })
  const [compileResult, setCompileResult] = useState(null)
  const [backtestJobs, setBacktestJobs] = useState([])
  const [testerReports, setTesterReports] = useState([])
  const [brokerAudit, setBrokerAudit] = useState(null)
  const [tradesLive, setTradesLive] = useState(null)
  const [executionQuality, setExecutionQuality] = useState(null)
  const [tradeLearning, setTradeLearning] = useState(null)
  const [portfolioRisk, setPortfolioRisk] = useState(null)
  const [selectedReportId, setSelectedReportId] = useState('')
  const [reportDetail, setReportDetail] = useState(null)
  const [reportDetailError, setReportDetailError] = useState('')
  const [trainingStatus, setTrainingStatus] = useState(null)
  const [trainingJobs, setTrainingJobs] = useState([])
  const [trainingRuns, setTrainingRuns] = useState([])
  const [trainingRegistry, setTrainingRegistry] = useState(null)
  const [outcomeLearning, setOutcomeLearning] = useState(null)
  const [spreadQuality, setSpreadQuality] = useState(null)
  const [registryReview, setRegistryReview] = useState(null)
  const [registryReviewReason, setRegistryReviewReason] = useState('')
  const [trainingPrediction, setTrainingPrediction] = useState(null)
  const [scalpShadow, setScalpShadow] = useState(null)
  const [volatileEvents, setVolatileEvents] = useState([])
  const [eventApprovals, setEventApprovals] = useState([])
  const [eventOutcomes, setEventOutcomes] = useState(null)
  const [eventAnalysis, setEventAnalysis] = useState(null)
  const [eventForm, setEventForm] = useState({
    bot_id: '',
    event_key: '',
    symbol: 'XAUUSD',
    risk_percent: 2,
    max_spread_points: 250,
  })
  const [trainingForm, setTrainingForm] = useState({
    symbol: 'XAUUSD',
    timeframe: 'M15',
    source: 'yahoo',
    horizon_bars: 16,
    min_rows: 500,
    market_sources: 'yahoo,biquote',
    include_macro: true,
    include_calendar: true,
  })
  const [scalpTrainForm, setScalpTrainForm] = useState({
    stop_atr_mult: 0.7,
    target_atr_mult: 0.8,
    max_bars: 12,
    spread: 0.30,
    spread_stress: 0,
    slippage_price: 0.05,
    commission_per_lot: 7.0,
    risk_per_trade_currency: 1.0,
    holdout_bars: 0,
    use_bot_execution_config: true,
  })
  const [portfolioCapsForm, setPortfolioCapsForm] = useState({ stop_risk_cap_percent: 3, max_same_direction_usd_positions: 2, margin_utilization_warn_percent: 30 })
  const [backtestForm, setBacktestForm] = useState({
    symbol: 'XAUUSD',
    period: 'M15',
    from: '2026.11.01',
    to: '2026.12.20',
    model: 1,
    deposit: 10000,
    inputs: 'InpUseControlFile=false\nInpWriteStatusFile=false\nInpEnableTrading=true',
  })
  const [chatStatus, setChatStatus] = useState(null)
  const [chatSessions, setChatSessions] = useState([])
  const [chatActiveId, setChatActiveId] = useState(null)
  const [chatMessages, setChatMessages] = useState([])
  const [chatOrphanActions, setChatOrphanActions] = useState([])
  const [chatInput, setChatInput] = useState('')
  const [chatSending, setChatSending] = useState(false)
  const [chatResolving, setChatResolving] = useState(null)
  const [chatError, setChatError] = useState('')
  const [chatAccountId, setChatAccountId] = useState('')
  const [chatDockOpen, setChatDockOpen] = useState(false)
  const [chatDockExpanded, setChatDockExpanded] = useState(false)
  const chatDockRef = useRef(null)
  const chatLauncherRef = useRef(null)
  const chatDockInputRef = useRef(null)

  const safe = useCallback(async (promise, fallback) => {
    try {
      return await promise
    } catch {
      return fallback
    }
  }, [])

  const load = useCallback(async () => {
    let nextHealth = null
    let healthUnauthorized = false
    try {
      nextHealth = await api.get('/api/health')
    } catch (err) {
      healthUnauthorized = err?.status === 401
    }
    setHealth(nextHealth)
    if (!nextHealth) {
      if (healthUnauthorized) {
        setNeedsToken(true)
        setError('')
      } else {
        setError(`Backend is not reachable at ${api.base}. Data on this page is frozen at the last successful update. Start the backend with: python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`)
      }
      return
    }
    setNeedsToken(false)
    setError('')
    const [nextAccounts, nextBots, nextHorizons, nextDecisions, nextEvents, nextRisk, nextMt5, nextEa, nextRevenue, nextBacktestJobs, nextTesterReports, nextTrainingStatus, nextTrainingJobs, nextTrainingRuns, nextTrainingRegistry, nextOutcomeLearning, nextSpreadQuality, nextVolatileEvents, nextEventApprovals, nextAiStatus, nextAiProviders, nextAiScorecard, nextTradesLive, nextEventOutcomes, nextBrokerAudit, nextExecutionQuality, nextTradeLearning, nextScalpShadow, nextPortfolioRisk, nextChatStatus, nextAutonomy] = await Promise.all([
      safe(api.get('/api/accounts'), []),
      safe(api.get('/api/bots'), []),
      safe(api.get('/api/bots/horizons'), { presets: [] }),
      safe(api.get('/api/ai/decisions'), []),
      safe(api.get('/api/risk/events'), []),
      safe(api.get('/api/risk'), null),
      safe(api.get('/api/mt5/status'), null),
      safe(api.get('/api/mt5/ea-status'), null),
      safe(api.get('/api/analytics/revenue'), null),
      safe(api.get('/api/backtests/jobs'), []),
      safe(api.get('/api/backtests/reports'), []),
      safe(api.get('/api/training/status'), null),
      safe(api.get('/api/training/jobs'), []),
      safe(api.get('/api/training/runs'), []),
      safe(api.get('/api/training/registry'), null),
      safe(api.get('/api/training/outcome-learning'), null),
      safe(api.get('/api/training/spread-quality'), null),
      safe(api.get('/api/event-trading/opportunities'), { events: [] }),
      safe(api.get('/api/event-trading/approvals'), []),
      safe(api.get('/api/ai/status'), null),
      safe(api.get('/api/ai/providers'), { presets: [] }),
      safe(api.get('/api/ai/scorecard'), []),
      safe(api.get('/api/trades/live'), null),
      safe(api.get('/api/event-trading/outcomes'), null),
      safe(api.get('/api/broker-audit/latest'), null),
      safe(api.get('/api/trades/execution'), null),
      safe(api.get('/api/trades/learning'), null),
      safe(api.get('/api/training/scalp-shadow'), null),
      safe(api.get('/api/risk/portfolio'), null),
      safe(api.get('/api/chat/status'), null),
      safe(api.get('/api/autonomy'), null),
    ])
    setAccounts(nextAccounts || [])
    setBots(nextBots || [])
    setAutonomy(nextAutonomy)
    setHorizonPresets(nextHorizons?.presets || [])
    setDecisions(nextDecisions || [])
    setEvents(nextEvents || [])
    setRisk(nextRisk)
    setMt5(nextMt5)
    setEaStatus(nextEa)
    setRevenueAnalytics(nextRevenue)
    setBacktestJobs(nextBacktestJobs || [])
    setTesterReports(nextTesterReports || [])
    setTrainingStatus(nextTrainingStatus)
    setTrainingJobs(nextTrainingJobs || [])
    setTrainingRuns(nextTrainingRuns || [])
    setTrainingRegistry(nextTrainingRegistry)
    setOutcomeLearning(nextOutcomeLearning)
    setSpreadQuality(nextSpreadQuality)
    const loadedVolatileEvents = nextVolatileEvents?.events || []
    setVolatileEvents(loadedVolatileEvents)
    setEventApprovals(nextEventApprovals || [])
    setAiStatus(nextAiStatus)
    setAiProviders(nextAiProviders?.presets || [])
    setAiScorecard(nextAiScorecard || [])
    setTradesLive(nextTradesLive)
    setEventOutcomes(nextEventOutcomes)
    setBrokerAudit(nextBrokerAudit)
    setExecutionQuality(nextExecutionQuality)
    setTradeLearning(nextTradeLearning)
    setScalpShadow(nextScalpShadow)
    setPortfolioRisk(nextPortfolioRisk)
    setChatStatus(nextChatStatus)
    setEventForm((current) => {
      const next = { ...current }
      const validBot = (nextBots || []).some((bot) => String(bot.id) === String(next.bot_id))
      if (!validBot) next.bot_id = nextBots?.length ? String(nextBots[0].id) : ''
      const validEvent = loadedVolatileEvents.some((item) => volatileEventKey(item) === next.event_key)
      if (!validEvent && loadedVolatileEvents.length) {
        const preferred = loadedVolatileEvents.find((item) => item.event_type === 'nfp' && item.phase !== 'expired')
          || loadedVolatileEvents.find((item) => item.phase !== 'expired')
          || loadedVolatileEvents[0]
        next.event_key = volatileEventKey(preferred)
      }
      return next.bot_id === current.bot_id && next.event_key === current.event_key ? current : next
    })
    /* only stamp the refresh time after data actually loaded — stamping it on a
       failed health check made frozen data look freshly updated in the header */
    setLastUpdated(new Date())
  }, [safe])

  const saveApiToken = useCallback(() => {
    const value = tokenInput.trim()
    if (!value) return
    try {
      window.localStorage.setItem('moneymore_api_token', value)
    } catch { /* storage unavailable — token will not persist */ }
    setTokenInput('')
    setNeedsToken(false)
    load()
  }, [tokenInput, load])

  useEffect(() => {
    if (paused) return undefined
    const initial = window.setTimeout(load, 0)
    const timer = window.setInterval(load, refreshIntervalMs)
    return () => {
      window.clearTimeout(initial)
      window.clearInterval(timer)
    }
  }, [load, paused, refreshIntervalMs])

  useEffect(() => {
    if (!notice || noticeHovered) return undefined
    const timeout = window.setTimeout(() => setNotice(''), 5000)
    return () => window.clearTimeout(timeout)
  }, [notice, noticeHovered])

  useEffect(() => {
    if (tab !== 'chat' && !chatDockOpen) return undefined
    loadChatSessions(true)
    return undefined
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, chatDockOpen])

  useEffect(() => {
    const dialog = chatDockRef.current
    if (!dialog) return undefined
    if (!chatDockOpen) {
      if (dialog.open) dialog.close()
      return undefined
    }
    if (!dialog.open) dialog.show()
    const frame = window.requestAnimationFrame(() => chatDockInputRef.current?.focus())
    return () => window.cancelAnimationFrame(frame)
  }, [chatDockOpen])

  useEffect(() => {
    document.body.classList.toggle('sidebar-open', sidebarOpen)
    return () => document.body.classList.remove('sidebar-open')
  }, [sidebarOpen])

  useEffect(() => {
    if (!sidebarOpen) return undefined
    closeButtonRef.current?.focus()
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') closeSidebar({ restoreFocus: true })
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [sidebarOpen])

  useEffect(() => {
    document.body.classList.toggle('dialog-open', Boolean(confirmation))
    return () => document.body.classList.remove('dialog-open')
  }, [confirmation])

  useEffect(() => {
    if (!confirmation) return undefined
    confirmCancelRef.current?.focus()
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        closeConfirmation({ restoreFocus: true })
        return
      }
      if (event.key !== 'Tab') return
      const focusable = Array.from(confirmDialogRef.current?.querySelectorAll('button') || [])
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [confirmation])

  useEffect(() => {
    if (!selectedReportId) return undefined
    const dialog = reportDialogRef.current
    if (!dialog) return undefined
    if (!dialog.open) dialog.showModal()
    if ('closedBy' in HTMLDialogElement.prototype) return undefined

    let pressedOutside = false
    const outsideDialog = (event) => {
      const rect = dialog.getBoundingClientRect()
      return event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom
    }
    const handlePointerDown = (event) => {
      pressedOutside = outsideDialog(event)
    }
    const handlePointerUp = (event) => {
      if (pressedOutside && outsideDialog(event)) dialog.close()
      pressedOutside = false
    }
    dialog.addEventListener('pointerdown', handlePointerDown)
    dialog.addEventListener('pointerup', handlePointerUp)
    return () => {
      dialog.removeEventListener('pointerdown', handlePointerDown)
      dialog.removeEventListener('pointerup', handlePointerUp)
    }
  }, [selectedReportId])

  useEffect(() => {
    const desktopMedia = window.matchMedia('(min-width: 1181px)')
    const syncDesktopLayout = () => {
      setDesktopLayout(desktopMedia.matches)
      if (desktopMedia.matches) setSidebarOpen(false)
    }
    syncDesktopLayout()
    desktopMedia.addEventListener('change', syncDesktopLayout)
    return () => desktopMedia.removeEventListener('change', syncDesktopLayout)
  }, [])

  useEffect(() => {
    document.title = `${pageCopy[tab].title} — Money More Console`
  }, [tab])

  useEffect(() => {
    const handlePopState = () => {
      setTab(tabFromLocation())
      focusMain()
    }
    window.addEventListener('popstate', handlePopState)
    return () => window.removeEventListener('popstate', handlePopState)
  }, [])

  function focusMain() {
    window.requestAnimationFrame(() => {
      window.scrollTo(0, 0)
      mainRef.current?.focus({ preventScroll: true })
    })
  }

  function closeSidebar({ restoreFocus = false } = {}) {
    setSidebarOpen(false)
    if (restoreFocus) {
      window.requestAnimationFrame(() => menuButtonRef.current?.focus())
    }
  }

  function selectTab(nextTab, event) {
    if (event) {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return
      event.preventDefault()
    }
    setTab(nextTab)
    closeSidebar()
    const url = new URL(window.location.href)
    if (nextTab === 'overview') url.searchParams.delete('tab')
    else url.searchParams.set('tab', nextTab)
    window.history.pushState(null, '', url)
    focusMain()
  }

  function minimizeChatDock({ restoreFocus = true } = {}) {
    setChatDockOpen(false)
    setChatDockExpanded(false)
    if (restoreFocus) window.requestAnimationFrame(() => chatLauncherRef.current?.focus())
  }

  function toggleChatDock() {
    if (chatDockOpen) minimizeChatDock()
    else setChatDockOpen(true)
  }

  function openFullChatPage() {
    minimizeChatDock({ restoreFocus: false })
    selectTab('chat')
  }

  function openChatProviderSetup() {
    minimizeChatDock({ restoreFocus: false })
    selectTab('ai')
  }

  async function refreshNow() {
    setRefreshing(true)
    try {
      await load()
    } finally {
      setRefreshing(false)
    }
  }

  async function forceRefresh() {
    try {
      if ('serviceWorker' in navigator) {
        const registrations = await navigator.serviceWorker.getRegistrations()
        await Promise.all(registrations.map((registration) => registration.unregister()))
      }
      if ('caches' in window) {
        const keys = await caches.keys()
        await Promise.all(keys.map((key) => caches.delete(key)))
      }
      sessionStorage.clear()
      // localStorage is preserved on purpose: it holds the API token and preferences.
    } finally {
      window.location.reload()
    }
  }

  async function runAction(label, action, successMessage = 'Action completed.') {
    setBusy(label)
    setError('')
    setNotice('')
    try {
      const result = await action()
      await load()
      const responseMessage = typeof result?.message === 'string' ? result.message : typeof result?.detail === 'string' ? result.detail : ''
      setNotice(responseMessage || successMessage)
      return result
    } catch (err) {
      setError(err.message)
      return null
    } finally {
      setBusy('')
    }
  }

  function startRegistryReview(item, action) {
    setRegistryReview({ id: item.id, action, label: item.model_path ? item.model_path.split('\\').pop().split('/').pop() : `artifact ${item.id}` })
    setRegistryReviewReason('')
  }

  function cancelRegistryReview() {
    setRegistryReview(null)
    setRegistryReviewReason('')
  }

  async function submitRegistryReview(event) {
    event.preventDefault()
    if (!registryReview) return
    const review = registryReview
    const result = await runAction(
      `model-review-${review.id}`,
      () => api.post(`/api/training/registry/${review.id}/review`, { action: review.action, reason: registryReviewReason.trim() }),
      `${MODEL_REVIEW_ACTIONS[review.action] || 'Model review'} recorded.`,
    )
    if (result) cancelRegistryReview()
  }

  function applyChatPayload(payload) {
    if (!payload) return
    setChatMessages(payload.messages || [])
    setChatOrphanActions(payload.orphan_actions || [])
    if (payload.session) setChatActiveId(payload.session.id)
  }

  async function loadChatSessions(selectFirst = false) {
    try {
      const sessions = await api.get('/api/chat/sessions')
      setChatSessions(sessions || [])
      if (selectFirst && sessions?.length && !chatActiveId) {
        await openChatSession(sessions[0].id)
      } else if (chatActiveId) {
        await openChatSession(chatActiveId)
      }
      return sessions
    } catch {
      return []
    }
  }

  async function openChatSession(sessionId) {
    try {
      const payload = await api.get(`/api/chat/sessions/${sessionId}`)
      applyChatPayload(payload)
      setChatError('')
    } catch (err) {
      setChatError(err.message)
    }
  }

  async function createChatSession() {
    setChatError('')
    try {
      const payload = await api.post('/api/chat/sessions', {
        title: 'New chat',
        account_id: effectiveChatAccountId ? Number(effectiveChatAccountId) : null,
      })
      applyChatPayload(payload)
      await loadChatSessions()
    } catch (err) {
      setChatError(err.message)
    }
  }

  async function deleteChatSession(sessionId) {
    try {
      await api.delete(`/api/chat/sessions/${sessionId}`)
      if (chatActiveId === sessionId) {
        setChatActiveId(null)
        setChatMessages([])
        setChatOrphanActions([])
      }
      await loadChatSessions()
    } catch (err) {
      setChatError(err.message)
    }
  }

  async function sendChatMessage() {
    const content = chatInput.trim()
    if (!content || chatSending) return
    let sessionId = chatActiveId
    setChatError('')
    try {
      if (!sessionId) {
        const created = await api.post('/api/chat/sessions', {
          title: 'New chat',
          account_id: effectiveChatAccountId ? Number(effectiveChatAccountId) : null,
        })
        sessionId = created.session.id
        applyChatPayload(created)
      }
      setChatSending(true)
      setChatInput('')
      setChatMessages((current) => [...current, { id: `pending-${Date.now()}`, role: 'user', content, actions: [] }])
      const payload = await api.post(`/api/chat/sessions/${sessionId}/messages`, { content })
      applyChatPayload(payload)
      loadChatSessions()
    } catch (err) {
      setChatError(err.message)
      if (sessionId) await openChatSession(sessionId)
    } finally {
      setChatSending(false)
    }
  }

  async function resolveChatAction(action, approved) {
    setChatResolving(action.id)
    setChatError('')
    try {
      const payload = await api.post(`/api/chat/actions/${action.id}/resolve`, { approved })
      applyChatPayload(payload)
      load()
    } catch (err) {
      setChatError(err.message)
    } finally {
      setChatResolving(null)
    }
  }

  function updateEventForm(changes) {
    setEventForm((current) => ({ ...current, ...changes }))
    setEventAnalysis(null)
  }

  function selectedVolatileEvent() {
    return volatileEvents.find((item) => volatileEventKey(item) === eventForm.event_key) || null
  }

  async function reviewEventAnalysis() {
    const { source, event_id: eventId } = splitVolatileEventKey(eventForm.event_key)
    if (!eventForm.bot_id || !source || !eventId) {
      setError('Select a bot and volatile event before reviewing analysis.')
      return
    }
    const params = new URLSearchParams({
      bot_id: String(eventForm.bot_id),
      event_source: source,
      event_id: eventId,
      symbol: eventForm.symbol,
    })
    const result = await runAction('review-event', () => api.get(`/api/event-trading/analysis?${params.toString()}`), 'Event analysis loaded.')
    if (result) setEventAnalysis(result.analysis)
  }

  function approveSelectedVolatileEvent() {
    const item = selectedVolatileEvent()
    const { source, event_id: eventId } = splitVolatileEventKey(eventForm.event_key)
    if (!item || !eventAnalysis) {
      setError('Review the event analysis before approving volatile-event execution.')
      return
    }
    requestConfirmation({
      eyebrow: 'Manual approval required',
      title: `Approve ${item.title}?`,
      message: `This arms only the selected event for the selected bot. Risk is capped at ${eventForm.risk_percent}% with spread cap ${eventForm.max_spread_points} points. The EA still requires post-release data, direction mapping, spread checks, and a closed-bar setup.`,
      confirmLabel: 'Approve Event',
      tone: 'danger',
      action: () => runAction('approve-event', async () => {
        const result = await api.post('/api/event-trading/approve', {
          bot_id: Number(eventForm.bot_id),
          event_source: source,
          event_id: eventId,
          symbol: eventForm.symbol,
          risk_percent: Number(eventForm.risk_percent),
          max_spread_points: Number(eventForm.max_spread_points),
          max_positions: 1,
        })
        if (result?.analysis) setEventAnalysis(result.analysis)
      }, `Approval recorded for ${item.title}.`),
    })
  }

  function revokeVolatileEvent(approval) {
    requestConfirmation({
      eyebrow: 'Event control',
      title: `Revoke ${approval.event_title}?`,
      message: 'The event approval will be removed and the control file rewritten. If the bot is not manually configured for volatile events, this blocks the event.',
      confirmLabel: 'Revoke Approval',
      tone: 'danger',
      action: () => runAction(`revoke-event-${approval.id}`, () => api.post('/api/event-trading/revoke', {
        bot_id: approval.bot_id,
        event_source: approval.event_source,
        event_id: approval.event_id,
      }), `Approval revoked for ${approval.event_title}.`),
    })
  }

  function toggleVolatileConfiguration(bot) {
    const enabling = !bot.volatile_events_enabled
    requestConfirmation({
      eyebrow: 'Bot configuration',
      title: `${enabling ? 'Enable' : 'Disable'} volatile events for ${bot.name}?`,
      message: enabling
        ? 'This is a manual configuration opt-in. Future supported high-impact USD events can be armed without another click, but execution still uses neutral-until-released direction logic, reduced risk, spread caps, one position, and closed-bar confirmation.'
        : 'Future volatile events will no longer be armed through configuration. Existing explicit approvals can still apply unless revoked.',
      confirmLabel: enabling ? 'Enable in Configuration' : 'Disable Configuration',
      tone: enabling ? 'danger' : 'neutral',
      action: () => runAction(`volatile-config-${bot.id}`, () => api.patch(`/api/bots/${bot.id}`, {
        volatile_events_enabled: enabling,
      }), `Volatile-event configuration ${enabling ? 'enabled' : 'disabled'} for ${bot.name}.`),
    })
  }

  async function createAccount(event) {
    event.preventDefault()
    await runAction('create-account', async () => {
      await api.post('/api/accounts', accountForm)
      setAccountForm(emptyAccount)
    }, 'Account saved.')
  }

  function applyHorizonPreset(value) {
    setHoldingHorizon(value)
    const preset = horizonPresets.find((item) => item.id === value)
    if (!preset) return
    setBotForm((current) => ({
      ...current,
      timeframe: preset.timeframe,
      strategy_mode: preset.strategy_mode,
      max_position_hold_hours: preset.max_position_hold_hours,
    }))
  }

  async function createBot(event) {
    event.preventDefault()
    await runAction('create-bot', async () => {
      await api.post('/api/bots', {
        ...botForm,
        holding_horizon: holdingHorizon === 'custom' ? null : holdingHorizon,
        account_id: botForm.account_id ? Number(botForm.account_id) : null,
        symbols: botForm.symbols.split(',').map((item) => item.trim()).filter(Boolean),
        max_risk_percent: Number(botForm.max_risk_percent),
        max_daily_loss_percent: Number(botForm.max_daily_loss_percent),
        max_drawdown_percent: Number(botForm.max_drawdown_percent),
        float_shield_percent: Number(botForm.float_shield_percent),
        atr_stop_mult: Number(botForm.atr_stop_mult),
        atr_target_mult: Number(botForm.atr_target_mult),
        micro_scalp_ack: Boolean(botForm.micro_scalp_ack),
        max_positions: Number(botForm.max_positions),
        max_spread_points: Number(botForm.max_spread_points),
        max_position_hold_hours: Number(botForm.max_position_hold_hours),
      })
    }, 'Bot profile created.')
  }

  async function analyze(event) {
    event.preventDefault()
    await runAction('analyze', async () => {
      await api.post('/api/ai/analyze', {
        ...aiForm,
        bot_id: aiForm.bot_id ? Number(aiForm.bot_id) : null,
        autonomy_level: aiForm.autonomy_level || null,
      })
    }, 'Market analysis completed.')
  }

  async function saveAiConfig(event) {
    event.preventDefault()
    await runAction('save-ai-config', async () => {
      await api.post('/api/ai/config', {
        provider: aiConfigForm.provider,
        model: aiConfigForm.model,
        base_url: aiConfigForm.base_url,
        api_key: aiConfigForm.api_key,
      })
      setAiConfigForm((current) => ({ ...current, api_key: '' }))
    }, 'AI provider configuration saved.')
  }

  async function clearAiConfig() {
    await runAction('clear-ai-config', async () => {
      await api.delete('/api/ai/config')
    }, 'External AI disabled; embedded rules engine is active.')
  }

  async function ingestTrainingData(event) {
    event.preventDefault()
    await runAction('ingest-training', async () => {
      await api.post('/api/training/ingest', {
        symbol: trainingForm.symbol,
        timeframe: trainingForm.timeframe,
        market_sources: trainingForm.market_sources.split(',').map((item) => item.trim()).filter(Boolean),
        include_macro: trainingForm.include_macro,
        include_calendar: trainingForm.include_calendar,
      })
    }, 'Training data ingestion started.')
  }

  async function startTrainingRun(event) {
    event.preventDefault()
    await runAction('train-model', async () => {
      await api.post('/api/training/train', {
        symbol: trainingForm.symbol,
        timeframe: trainingForm.timeframe,
        source: trainingForm.source,
        horizon_bars: Number(trainingForm.horizon_bars),
        min_rows: Number(trainingForm.min_rows),
        include_macro: trainingForm.include_macro,
        include_calendar: trainingForm.include_calendar,
      })
    }, 'Model training job started.')
  }

  async function runTrainingPrediction() {
    const result = await runAction('predict-model', async () => api.post('/api/training/predict', {
      symbol: trainingForm.symbol,
      timeframe: trainingForm.timeframe,
      source: trainingForm.source,
    }), 'Research inference completed.')
    if (result) setTrainingPrediction(result)
  }

  async function startScalpTraining() {
    await runAction('scalp-train', async () => api.post('/api/training/scalp-train', {
      symbol: trainingForm.symbol,
      timeframe: trainingForm.timeframe,
      source: trainingForm.source,
      include_macro: trainingForm.include_macro,
      include_calendar: trainingForm.include_calendar,
      stop_atr_mult: Number(scalpTrainForm.stop_atr_mult),
      target_atr_mult: Number(scalpTrainForm.target_atr_mult),
      max_bars: Number(scalpTrainForm.max_bars),
      spread: Number(scalpTrainForm.spread),
      spread_stress: Number(scalpTrainForm.spread_stress),
      slippage_price: Number(scalpTrainForm.slippage_price),
      commission_per_lot: Number(scalpTrainForm.commission_per_lot),
      risk_per_trade_currency: Number(scalpTrainForm.risk_per_trade_currency),
      holdout_bars: Number(scalpTrainForm.holdout_bars),
      use_bot_execution_config: Boolean(scalpTrainForm.use_bot_execution_config),
    }), 'Cost-aware scalp training started.')
  }

  async function refreshScalpShadow() {
    const result = await runAction('scalp-shadow', async () => api.post('/api/training/scalp-shadow', {
      symbol: trainingForm.symbol,
      timeframe: trainingForm.timeframe,
      source: trainingForm.source,
    }), 'Scalp shadow inference recorded.')
    if (result) setScalpShadow(await safe(api.get('/api/training/scalp-shadow'), scalpShadow))
  }

  async function compileEa() {
    const result = await runAction('compile', () => api.post('/api/backtests/compile', { install: true }), 'Compilation completed.')
    if (result) setCompileResult(result)
  }

  async function importBrokerAudit(allowPartial = false) {
    const result = await runAction(allowPartial ? 'import-partial-broker-audit' : 'import-broker-audit', () => api.post('/api/broker-audit/import', { allow_partial: allowPartial }), 'Broker audit import checked.')
    if (result) setBrokerAudit(await safe(api.get('/api/broker-audit/latest'), brokerAudit))
  }

  function closeTesterReport() {
    reportRequestRef.current += 1
    setSelectedReportId('')
    setReportDetail(null)
    setReportDetailError('')
  }

  async function selectTesterReport(reportId) {
    if (selectedReportId === reportId) return
    const requestId = reportRequestRef.current + 1
    reportRequestRef.current = requestId
    setSelectedReportId(reportId)
    setReportDetail(null)
    setReportDetailError('')
    const detail = await safe(api.get(`/api/backtests/report?path=${encodeURIComponent(reportId)}`), null)
    if (reportRequestRef.current !== requestId) return
    if (detail) setReportDetail(detail)
    else setReportDetailError('The report file or parsed detail could not be loaded from tester_runs.')
  }

  async function runBacktest(event) {
    event.preventDefault()
    const inputs = {}
    backtestForm.inputs.split('\n').forEach((line) => {
      const [key, ...rest] = line.split('=')
      if (key.trim() && rest.length) inputs[key.trim()] = rest.join('=').trim()
    })
    await runAction('run-backtest', () => api.post('/api/backtests/run', {
      symbol: backtestForm.symbol,
      period: backtestForm.period,
      from: backtestForm.from,
      to: backtestForm.to,
      model: Number(backtestForm.model),
      deposit: Number(backtestForm.deposit),
      inputs,
    }), 'Backtest job started.')
  }

  function requestConfirmation(config) {
    confirmationReturnFocusRef.current = document.activeElement
    setConfirmation(config)
  }

  function closeConfirmation({ restoreFocus = false } = {}) {
    setConfirmation(null)
    if (restoreFocus) {
      window.requestAnimationFrame(() => confirmationReturnFocusRef.current?.focus?.())
    }
  }

  function confirmSelection() {
    const action = confirmation?.action
    closeConfirmation({ restoreFocus: true })
    action?.()
  }

  function startAutonomousTrading(botId) {
    const bot = bots.find((item) => Number(item.id) === Number(botId))
    if (!bot) {
      setError('Select a bot profile before starting autonomous trading.')
      return
    }
    const account = accounts.find((item) => String(item.id) === String(bot.account_id))
    const environment = account?.environment || 'unknown'
    const killNote = (autonomy?.global_kill_switch ?? risk?.global_kill_switch)
      ? ' Because the global kill switch is currently engaged, this explicit confirmation also clears it for the selected profile.'
      : ''
    const validationNote = autonomy?.validation?.activation_eligible
      ? 'Strict cost-aware ML validation is marked as passed.'
      : 'Strict cost-aware ML validation has not passed, so this is a manual risk-controlled override rather than a validated-edge claim.'
    const accountNote = environment === 'demo'
      ? 'The assigned account is marked demo.'
      : `Warning: the assigned account is marked ${environment}; confirm that autonomous execution there is intentional.`
    requestConfirmation({
      eyebrow: 'Autonomous execution',
      title: `Start autonomous trading on ${bot.name}?`,
      message: `This persists the autonomous setting, writes enabled=1 to the MT5 control file, and allows the attached expert advisor to open new trades when its closed-bar rules pass.${killNote} ${validationNote} ${accountNote} Deterministic spread, position, loss, drawdown, float-shield, catastrophic-floor, and maximum-age limits remain enforced.`,
      confirmLabel: 'Start Autonomous Trading',
      tone: environment === 'demo' ? 'warning' : 'danger',
      action: () => runAction('autonomy-start', () => api.post('/api/autonomy/start', {
        bot_id: botId,
        clear_kill_switch: true,
        reason: 'dashboard manual autonomous start',
      }), 'Autonomous trading start requested.'),
    })
  }

  function pauseAutonomousTrading(botId) {
    runAction('autonomy-pause', () => api.post('/api/autonomy/pause', {
      bot_id: botId,
      reason: 'dashboard manual autonomous pause',
    }), 'Autonomous trading paused.')
  }

  function changeBotAutonomyLevel(botId, level) {
    const bot = bots.find((item) => Number(item.id) === Number(botId))
    if (!bot || !level || normalizeAutonomyLevel(bot.autonomy_level) === level) return
    requestConfirmation({
      eyebrow: 'Autonomy level',
      title: `Set ${bot.name} to ${level}?`,
      message: `This moves the bot to ${level} on the autonomy ladder and rewrites its MT5 control file.${level === 'full-autonomous' ? ' Full autonomy gives the app power of attorney: it makes and applies its own decisions on its own schedule while the EA executes; hard risk limits still apply.' : ''}`,
      confirmLabel: 'Set Autonomy Level',
      tone: level === 'full-autonomous' ? 'warning' : 'info',
      action: () => runAction('autonomy-level', () => api.patch(`/api/bots/${botId}`, { autonomy_level: level }), `Autonomy level set to ${level} for ${bot.name}.`),
    })
  }

  function haltBot(bot) {
    requestConfirmation({
      eyebrow: 'Execution control',
      title: `Halt ${bot.name}?`,
      message: 'New execution will be blocked until the bot is explicitly restarted. Open positions are not closed by this action.',
      confirmLabel: 'Halt Bot',
      tone: 'danger',
      action: () => runAction(`halt-${bot.id}`, () => api.post(`/api/bots/${bot.id}/halt`), `Halt requested for ${bot.name}.`),
    })
  }

  function updateKillSwitch(enabled) {
    requestConfirmation({
      eyebrow: 'Global risk control',
      title: enabled ? 'Engage the global kill switch?' : 'Clear the global kill switch?',
      message: enabled
        ? 'All bot control files will block new execution. Open positions are not closed by this action.'
        : 'Bots remain stopped, but future starts will no longer be blocked globally.',
      confirmLabel: enabled ? 'Engage Kill Switch' : 'Clear Kill Switch',
      tone: enabled ? 'danger' : 'warning',
      action: () => runAction(enabled ? 'kill-on' : 'kill-off', () => api.post('/api/risk/kill-switch', { enabled, reason: 'dashboard manual action' }), enabled ? 'Global kill switch engaged.' : 'Global kill switch cleared.'),
    })
  }

  async function savePortfolioCaps() {
    const result = await runAction('portfolio-caps', () => api.post('/api/risk/portfolio-caps', {
      stop_risk_cap_percent: Number(portfolioCapsForm.stop_risk_cap_percent),
      max_same_direction_usd_positions: Number(portfolioCapsForm.max_same_direction_usd_positions),
      margin_utilization_warn_percent: Number(portfolioCapsForm.margin_utilization_warn_percent),
    }), 'Portfolio visibility thresholds saved.')
    if (result) setPortfolioRisk(result)
  }

  function updateCatastrophicOverride(enabled) {
    requestConfirmation({
      eyebrow: 'Manual liquidity-sweep exception',
      title: enabled ? 'Allow a time-boxed catastrophic-floor exception?' : 'Clear the catastrophic-floor exception?',
      message: enabled
        ? 'This is a manual override only. The EA will not automatically decide that a drawdown is a stop-loss sweep. The exception expires automatically and must never be treated as proof that a losing trade will recover.'
        : 'The 50% catastrophic equity floor returns to its normal deterministic behavior.',
      confirmLabel: enabled ? 'Enable Timed Exception' : 'Clear Exception',
      tone: enabled ? 'danger' : 'warning',
      action: () => runAction(enabled ? 'catastrophic-override-on' : 'catastrophic-override-off', () => api.post('/api/risk/catastrophic-override', {
        enabled,
        reason: catastrophicOverrideForm.reason,
        hours: Number(catastrophicOverrideForm.hours),
      }), enabled ? 'Timed catastrophic-floor exception enabled.' : 'Catastrophic-floor exception cleared.'),
    })
  }

  const runningBots = bots.filter((bot) => bot.status === 'running').length
  const effectiveChatAccountId = chatAccountId || String(chatStatus?.mcp_accounts?.[0]?.id || '')
  const connectedAccounts = accounts.filter((account) => ['connected', 'mcp-connected'].includes(account.status)).length
  const currentPage = pageCopy[tab] || pageCopy.overview
  const recentRiskEvents = events.filter((event) => ['critical', 'warning'].includes(event.severity)).slice(0, 5)
  const catastrophicOverride = risk?.catastrophic_override || {}
  const revenueSummary = revenueAnalytics?.summary || {}
  const revenueSeries = Array.isArray(revenueAnalytics?.series) ? revenueAnalytics.series : []
  const recentRevenueSnapshots = revenueSeries.slice(-10).reverse()
  const floatingProfit = numericValue(revenueSummary.floating_profit)
  const observedChange = numericValue(revenueSummary.observed_change)
  const maxDrawdown = numericValue(revenueSummary.max_drawdown)
  const revenueAvailable = Boolean(revenueAnalytics?.available)
  const marketCoverage = trainingStatus?.coverage?.market_bars || []
  const macroCoverage = trainingStatus?.coverage?.macro_series || []
  const calendarCoverage = trainingStatus?.coverage?.economic_events || []
  const directionalTrainingRuns = trainingRuns.filter((run) => run.metrics?.walk_forward)
  const latestTrainingRun = directionalTrainingRuns[0] || (trainingStatus?.latest_run?.metrics?.walk_forward ? trainingStatus.latest_run : null)
  const latestTrainingAggregate = latestTrainingRun?.metrics?.walk_forward?.aggregate || {}
  const topTrainingFeatures = latestTrainingRun?.metrics?.top_permutation_features || []
  const trainingRegistryItems = Array.isArray(trainingRegistry?.items) ? trainingRegistry.items : []
  const trainingRegistrySummary = trainingRegistry?.summary || {}
  const trainingRegistryChampionCount = numericValue(trainingRegistrySummary.shadow_champion_count)
    ?? (Array.isArray(trainingRegistrySummary.shadow_champions) ? trainingRegistrySummary.shadow_champions.length : 0)
  const outcomeComposition = outcomeLearning?.composition || {}
  const outcomeReadiness = outcomeLearning?.readiness || {}
  const outcomeEvidenceGates = Array.isArray(outcomeReadiness.evidence_gates) ? outcomeReadiness.evidence_gates : []
  const outcomeBaselineGates = Array.isArray(outcomeReadiness.baseline_gates) ? outcomeReadiness.baseline_gates : []
  const outcomeShadowMetrics = outcomeLearning?.shadow?.metrics || {}
  const outcomeShadowInterval = outcomeShadowMetrics.expectancy_interval_95 || {}
  const outcomeOverlap = outcomeLearning?.shadow?.overlap_analysis || {}
  const outcomeRealizedMetrics = outcomeLearning?.realized?.metrics || {}
  const outcomeRealizedInterval = outcomeRealizedMetrics.expectancy_interval_95 || {}
  const outcomeSnapshot = outcomeLearning?.snapshot || {}
  const outcomeActions = Array.isArray(outcomeLearning?.recommended_actions) ? outcomeLearning.recommended_actions : []
  const spreadTotals = spreadQuality?.totals || {}
  const spreadSeries = Array.isArray(spreadQuality?.series) ? spreadQuality.series : []
  const primarySpreadSeries = spreadSeries
    .filter((item) => item.source === 'mt5')
    .sort((a, b) => (b.rows_total || 0) - (a.rows_total || 0))[0] || null
  const spreadCoveragePct = numericValue(spreadTotals.observed_coverage) !== null ? numericValue(spreadTotals.observed_coverage) * 100 : null
  const trainingBalancedAccuracy = numericValue(latestTrainingAggregate.balanced_accuracy_mean)
  const trainingRocAuc = numericValue(latestTrainingAggregate.roc_auc_mean)
  const trainingSelectiveHitRate = numericValue(latestTrainingAggregate.selective_hit_rate_mean)
  const trainingEdgeEvidence = latestTrainingRun?.status === 'completed'
    && trainingBalancedAccuracy !== null && trainingBalancedAccuracy >= 0.53
    && trainingRocAuc !== null && trainingRocAuc >= 0.56
    && trainingSelectiveHitRate !== null && trainingSelectiveHitRate >= 0.52
  const trainingInterpretation = latestTrainingRun?.status === 'completed'
    ? trainingEdgeEvidence
      ? 'Weak research signal only; it still requires broker-data and demo-forward validation.'
      : 'No reliable predictive edge demonstrated; keep this model research-only.'
    : 'Validation has not completed yet.'
  const activeEventApprovals = eventApprovals.filter((approval) => approval.approved && !approval.revoked_at)
  const selectedEvent = selectedVolatileEvent()
  const tradeRoundTrips = Array.isArray(tradesLive?.round_trips) ? tradesLive.round_trips : []
  const livePositions = Array.isArray(tradesLive?.positions) ? tradesLive.positions : []
  const livePositionByTicket = new Map(livePositions.map((position) => [String(position.ticket), position]))
  const tradeRows = tradeRoundTrips.map((trip) => {
    const livePosition = livePositionByTicket.get(String(trip.position_id))
    const commissionCost = numericValue(trip.commission) ?? 0
    const swapCost = trip.closed ? numericValue(trip.swap) ?? 0 : numericValue(livePosition?.swap ?? trip.swap) ?? 0
    const openResult = livePosition
      ? (numericValue(livePosition.profit) ?? 0) + swapCost + commissionCost
      : null
    return {
      ...trip,
      commissionCost,
      swapCost,
      cost: commissionCost + swapCost,
      result: trip.closed ? numericValue(trip.profit) : openResult,
    }
  }).sort((a, b) => String(b.open_time || '').localeCompare(String(a.open_time || '')))
  const closedTradeCount = numericValue(tradesLive?.analytics?.closed_trades) ?? 0
  const winningTradeCount = numericValue(tradesLive?.analytics?.winners) ?? 0
  const losingTradeCount = numericValue(tradesLive?.analytics?.losers) ?? 0
  const totalTradeCommission = tradeRows.reduce((total, trip) => total + trip.commissionCost, 0)
  const totalTradeSwap = tradeRows.reduce((total, trip) => total + trip.swapCost, 0)
  const tradeCostImpact = totalTradeCommission + totalTradeSwap
  const winnerLabel = winningTradeCount === 1 ? 'winner' : 'winners'
  const loserLabel = losingTradeCount === 1 ? 'loser' : 'losers'
  const executionSummary = executionQuality?.summary || {}
  const executionAttempts = Array.isArray(executionQuality?.latest_attempts) ? executionQuality.latest_attempts : []
  const executionBySymbol = Array.isArray(executionQuality?.by_symbol) ? executionQuality.by_symbol : []
  const learningOverall = tradeLearning?.overall || {}
  const learningDailyReviews = Array.isArray(tradeLearning?.daily_reviews) ? tradeLearning.daily_reviews : []
  const latestLearningDay = learningDailyReviews[0] || null
  const learningRecommendations = Array.isArray(tradeLearning?.recommendations) ? tradeLearning.recommendations : []
  const learningSegments = Array.isArray(tradeLearning?.segments) ? tradeLearning.segments : []
  const learningLineage = tradeLearning?.lineage || {}
  const learningOutcomeCategories = learningLineage.outcome_categories || {}
  const topLearningSegments = learningSegments
    .filter((segment) => ['symbol', 'setup', 'exit_reason', 'open_hour', 'volatility_regime', 'trend_regime', 'volume_regime', 'entry_delay_bucket'].includes(segment.dimension) && (segment.trades || 0) >= 2 && !['unattributed', 'unknown'].includes(segment.key))
    .sort((left, right) => Math.abs(right.net_profit || 0) - Math.abs(left.net_profit || 0))
    .slice(0, 8)
  const gateStatuses = Array.isArray(eaStatus?.gate_status) ? eaStatus.gate_status : []
  const winningTradesLabel = `${winningTradeCount} winning closed ${winningTradeCount === 1 ? 'trade' : 'trades'}`
  const losingTradesLabel = `${losingTradeCount} losing closed ${losingTradeCount === 1 ? 'trade' : 'trades'}`
  const testerReportTotals = testerReports.reduce((summary, report) => {
    const netProfit = numericValue(report.net_profit)
    if (netProfit !== null) {
      summary.netProfit += netProfit
      summary.positiveRuns += netProfit > 0 ? 1 : 0
      summary.negativeRuns += netProfit < 0 ? 1 : 0
      summary.flatRuns += netProfit === 0 ? 1 : 0
    }
    summary.grossProfit += numericValue(report.gross_profit) ?? 0
    summary.grossLoss += numericValue(report.gross_loss) ?? 0
    summary.totalTrades += numericValue(report.total_trades) ?? 0
    summary.totalDeals += numericValue(report.total_deals) ?? 0
    summary.profitTrades += numericValue(report.profit_trade_count) ?? 0
    summary.lossTrades += numericValue(report.loss_trade_count) ?? 0
    return summary
  }, {
    netProfit: 0,
    grossProfit: 0,
    grossLoss: 0,
    totalTrades: 0,
    totalDeals: 0,
    profitTrades: 0,
    lossTrades: 0,
    positiveRuns: 0,
    negativeRuns: 0,
    flatRuns: 0,
  })
  const testerReportSymbolTotals = Object.values(testerReports.reduce((groups, report) => {
    const symbol = report.symbol || 'Unknown'
    const group = groups[symbol] || {
      symbol,
      runs: 0,
      netProfit: 0,
      grossProfit: 0,
      grossLoss: 0,
      totalTrades: 0,
      lossTrades: 0,
      worstNetProfit: 0,
      largestLossTrade: 0,
    }
    const netProfit = numericValue(report.net_profit) ?? 0
    group.runs += 1
    group.netProfit += netProfit
    group.grossProfit += numericValue(report.gross_profit) ?? 0
    group.grossLoss += numericValue(report.gross_loss) ?? 0
    group.totalTrades += numericValue(report.total_trades) ?? 0
    group.lossTrades += numericValue(report.loss_trade_count) ?? 0
    group.worstNetProfit = Math.min(group.worstNetProfit, netProfit)
    group.largestLossTrade = Math.min(group.largestLossTrade, numericValue(report.largest_loss_trade) ?? 0)
    groups[symbol] = group
    return groups
  }, {})).map((group) => ({
    ...group,
    avgLossPerLosingTrade: group.lossTrades ? group.grossLoss / group.lossTrades : null,
  })).sort((a, b) => a.netProfit - b.netProfit)
  const testerReportRiskOvershoots = testerReports.filter((report) => {
    const deposit = numericValue(report.initial_deposit)
    const riskPercent = numericValue(report.risk_percent)
    const largestLoss = Math.abs(numericValue(report.largest_loss_trade) ?? 0)
    if (!deposit || !riskPercent || !largestLoss) return false
    return largestLoss > (deposit * riskPercent / 100) * 1.05
  })
  const overshootsWithoutFlattenInputs = testerReportRiskOvershoots.filter((report) => numericValue(report.scalp_flatten_minutes) === null).length
  const worstReportRiskOvershoot = testerReportRiskOvershoots.reduce((worst, report) => {
    const deposit = numericValue(report.initial_deposit) ?? 0
    const riskPercent = numericValue(report.risk_percent) ?? 0
    const budget = deposit * riskPercent / 100
    const largestLoss = Math.abs(numericValue(report.largest_loss_trade) ?? 0)
    const ratio = budget > 0 ? largestLoss / budget : 0
    return ratio > (worst?.ratio ?? 0) ? { report, budget, largestLoss, ratio } : worst
  }, null)
  const eventGateReports = testerReports
    .filter((report) => report.id.startsWith('event_gate') || report.id.startsWith('event_nfp'))
    .sort((a, b) => a.id.localeCompare(b.id))
  const positiveEventGateReports = eventGateReports.filter((report) => numericValue(report.net_profit) > 0).length
  const bestEventGateReport = eventGateReports.reduce((best, report) => (
    numericValue(report.net_profit) !== null && numericValue(report.net_profit) > (numericValue(best?.net_profit) ?? -Infinity) ? report : best
  ), null)
  const brokerAuditSymbols = Array.isArray(brokerAudit?.symbols) ? brokerAudit.symbols : []
  const priorityBrokerSymbols = brokerAuditSymbols.filter((item) => ['XAUUSD', 'EURUSD'].includes(item.symbol?.toUpperCase()))
  const brokerAuditRun = brokerAudit?.run || {}
  const brokerQualityAlerts = Array.isArray(brokerAudit?.quality_alerts) ? brokerAudit.quality_alerts : []
  const xauAuditSymbol = brokerAuditSymbols.find((item) => item.symbol?.toUpperCase() === 'XAUUSD')
  const selectedAiPreset = aiProviders.find((preset) => preset.name === aiConfigForm.provider) || {}

  return (
    <div className="shell">
      <div className="shell-body" inert={Boolean(confirmation)}>
      <a className="skip-link" href="#main-content">Skip to main content</a>
      {sidebarOpen && <button type="button" className="sidebar-backdrop" aria-label="Close navigation" onClick={() => closeSidebar()} />}
      <aside className={`sidebar${sidebarOpen ? ' open' : ''}`} id="primary-sidebar" aria-label="Workspace navigation">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true"><BrandMark /></div>
          <div className="brand-copy">
            <strong translate="no">Money More</strong>
            <span>MT5 control console</span>
          </div>
          <button type="button" ref={closeButtonRef} className="sidebar-close" aria-label="Close navigation" onClick={() => closeSidebar({ restoreFocus: true })}>×</button>
        </div>

        <nav className="nav-list" aria-label="Primary navigation">
          <span className="nav-section-label">Workspace</span>
          {navigation.map((item) => (
            <a
              key={item.id}
              href={item.id === 'overview' ? '/' : `/?tab=${item.id}`}
              className={tab === item.id ? 'active' : ''}
              aria-current={tab === item.id ? 'page' : undefined}
              onClick={(event) => selectTab(item.id, event)}
            >
              <NavIcon id={item.id} />
              <span className="nav-copy">
                <span>{item.label}</span>
                <small>{item.hint}</small>
              </span>
            </a>
          ))}
        </nav>

        <div className="sidebar-footer" role="group" aria-label="System status summary">
          <button type="button" className="primary sidebar-refresh" onClick={forceRefresh} title="Clear cached code and session state, then reload fresh">
            ⟳ Force Refresh
          </button>
          <div className="status-row">
            <span>Backend</span>
            <Pill tone={health ? 'good' : 'bad'}>{health ? 'Online' : 'Offline'}</Pill>
          </div>
          <div className="status-row">
            <span>Terminal</span>
            <Pill tone={mt5?.terminal_exists ? 'good' : 'warn'}>{mt5?.terminal_exists ? 'Detected' : 'Unknown'}</Pill>
          </div>
          <div className="status-row">
            <span>Kill switch</span>
            <Pill tone={risk?.global_kill_switch ? 'bad' : 'good'}>{risk?.global_kill_switch ? 'Engaged' : 'Clear'}</Pill>
          </div>
          <div className="status-row">
            <span>Version</span>
            <Pill tone="neutral">v{versionInfo.version}</Pill>
          </div>
        </div>
      </aside>

      <header className="mobile-appbar">
        <button type="button" ref={menuButtonRef} className="menu-button" aria-label="Open navigation" aria-controls="primary-sidebar" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(true)}>
          <span className="menu-lines" aria-hidden="true" />
        </button>
        <span className="mobile-appbar-actions">
          {!desktopLayout && <ThemeToggle />}
          <ProfileMenu accounts={accounts} refreshIntervalMs={refreshIntervalMs} onRefreshIntervalChange={handleRefreshIntervalChange} />
        </span>
      </header>

      <main className="main" id="main-content" tabIndex={-1} ref={mainRef}>
        <header className="topbar">
          <div className="topbar-copy">
            <span className="eyebrow">{currentPage.eyebrow}</span>
            <h1>{currentPage.title}</h1>
            <p>{currentPage.description}</p>
          </div>
          <div className="topbar-actions">
            <span className="refresh-meta">{lastUpdated ? `Updated ${formatTimestamp(lastUpdated)}` : 'Not updated yet'}</span>
            <button type="button" onClick={() => setPaused((current) => !current)}>{paused ? 'Resume Updates' : 'Pause Updates'}</button>
            <button type="button" className="secondary" onClick={refreshNow} disabled={refreshing}>{refreshing ? 'Refreshing…' : 'Refresh Data'}</button>
            <button type="button" className="secondary" onClick={forceRefresh} title="Clear cached code and session state, then reload fresh">Force Refresh</button>
            {desktopLayout && <ThemeToggle />}
          </div>
        </header>

        {error && (
          <div className="error-banner" role="alert">
            <strong>Action required</strong>
            <span>{error}</span>
          </div>
        )}
        {notice && !error && (
          <div className="notice-banner" role="status" onMouseEnter={() => setNoticeHovered(true)} onMouseLeave={() => setNoticeHovered(false)}>
            <strong>Completed</strong>
            <span>{notice}</span>
          </div>
        )}

        {tab === 'overview' && (
          <section className="page-grid" aria-label="Operational overview">
            <div className="stats-grid">
              <Card title="Accounts" value={accounts.length} detail={`${connectedAccounts} connected terminal links`} tone={connectedAccounts ? 'good' : 'neutral'} />
              <Card title="Running Bots" value={runningBots} detail={`${bots.length} configured profiles`} tone={runningBots ? 'good' : 'neutral'} />
              <Card title="AI Decisions" value={decisions.length} detail={decisions[0]?.action || 'No decisions recorded'} />
              <Card title="EA Bridge" value={eaStatus?.available ? 'Reporting' : 'Waiting'} detail={eaStatus?.available ? 'Status file detected' : 'Compile and attach the EA'} tone={eaStatus?.available ? 'good' : 'warn'} />
            </div>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>System Readiness</h2>
                  <p>Local terminal installation and control-file prerequisites.</p>
                </div>
                <Pill tone={mt5?.mql5_root_exists ? 'good' : 'bad'}>{mt5?.mql5_root_exists ? 'MT5 detected' : 'MT5 missing'}</Pill>
              </div>
              <div className="readiness-grid">
                <div className="readiness-item">
                  <span>MetaEditor</span>
                  <strong>{mt5?.metaeditor_exists ? 'Found' : 'Missing'}</strong>
                </div>
                <div className="readiness-item">
                  <span>Terminal</span>
                  <strong>{mt5?.terminal_exists ? 'Found' : 'Missing'}</strong>
                </div>
                <div className="readiness-item">
                  <span>MQL5 root</span>
                  <strong translate="no">{mt5?.mql5_root || 'Unknown'}</strong>
                </div>
                <div className="readiness-item">
                  <span>Control file</span>
                  <strong>{mt5?.files?.control_exists ? 'Written' : 'Not written'}</strong>
                </div>
              </div>
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Autonomy Boundary</h2>
                  <p>Deterministic limits stay outside the model.</p>
                </div>
                <Pill tone="warn">Strict</Pill>
              </div>
              <ul className="check-list">
                <li>AI can select bias, block trading, and scale risk down.</li>
                <li>AI cannot exceed trade, daily-loss, drawdown, spread, or position limits.</li>
                <li>Every entry requires a stop loss and exact money-at-risk sizing.</li>
                <li>Live trading remains disabled until demo evidence exists and the EA is attached.</li>
              </ul>
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Latest EA Heartbeat</h2>
                  <p>Most recent state reported by the terminal bridge.</p>
                </div>
                <Pill tone={eaStatus?.available ? 'good' : 'muted'}>{eaStatus?.available ? 'Live' : 'None'}</Pill>
              </div>
              {eaStatus?.available ? (
                <dl className="kv">
                  <div><dt>Equity</dt><dd>{eaStatus.equity ?? 'Unknown'}</dd></div>
                  <div><dt>Positions</dt><dd>{eaStatus.positions ?? 'Unknown'}</dd></div>
                  <div><dt>Halted</dt><dd>{String(eaStatus.halted ?? 'unknown')}</dd></div>
                  <div><dt>Updated</dt><dd>{eaStatus.timestamp || 'Unknown'}</dd></div>
                </dl>
              ) : <EmptyState title="No heartbeat yet">The EA has not written its status file. Compile the expert advisor and attach it to a configured terminal.</EmptyState>}
            </section>
          </section>
        )}

        {tab === 'accounts' && (
          <section className="two-column" aria-label="Account configuration">
            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Configured Accounts</h2>
                  <p>Terminal links available to the execution layer.</p>
                </div>
                <Pill>{accounts.length}</Pill>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th scope="col">Label</th><th scope="col">Login</th><th scope="col">Server</th><th scope="col">Status</th><th scope="col">Actions</th></tr>
                  </thead>
                  <tbody>
                    {accounts.map((account) => (
                      <tr key={account.id}>
                        <td data-label="Label"><strong>{account.label}</strong><small>{account.environment}</small></td>
                        <td data-label="Login" translate="no">{account.login}</td>
                        <td data-label="Server" translate="no">{account.server}</td>
                        <td data-label="Status"><Pill tone={toneForStatus(account.status)}>{account.status}</Pill></td>
                        <td data-label="Actions" className="actions">
                          <button type="button" disabled={busy === `test-mcp-${account.id}`} onClick={() => runAction(`test-mcp-${account.id}`, () => api.post(`/api/accounts/${account.id}/test-mcp`), `MCP test completed for ${account.label}.`)}>{busy === `test-mcp-${account.id}` ? 'Testing…' : 'Test MCP'}</button>
                          <button type="button" disabled={busy === `launch-${account.id}`} onClick={() => runAction(`launch-${account.id}`, () => api.post(`/api/accounts/${account.id}/launch-terminal`), `Terminal launch requested for ${account.label}.`)}>{busy === `launch-${account.id}` ? 'Launching…' : 'Launch'}</button>
                        </td>
                      </tr>
                    ))}
                    {!accounts.length && <tr><td colSpan="5"><EmptyState title="No accounts configured">Add a demo terminal connection before creating or running bots.</EmptyState></td></tr>}
                  </tbody>
                </table>
              </div>
              <p className="muted-text security-note">Passwords and MCP keys are encrypted with Windows DPAPI and are never returned by the API.</p>
            </section>

            <form className="panel form" onSubmit={createAccount}>
              <div className="panel-header">
                <div>
                  <h2>Add Account</h2>
                  <p>Use a demo account until execution evidence exists.</p>
                </div>
                <Pill tone="warn">Demo first</Pill>
              </div>
              <Field label="Label"><input required name="account-label" autoComplete="off" spellCheck={false} value={accountForm.label} onChange={(e) => setAccountForm({ ...accountForm, label: e.target.value })} /></Field>
              <div className="form-row">
                <Field label="Login"><input required name="account-login" autoComplete="off" spellCheck={false} inputMode="numeric" value={accountForm.login} onChange={(e) => setAccountForm({ ...accountForm, login: e.target.value })} /></Field>
                <Field label="Server"><input required name="account-server" autoComplete="off" spellCheck={false} value={accountForm.server} onChange={(e) => setAccountForm({ ...accountForm, server: e.target.value })} /></Field>
              </div>
              <div className="form-row">
                <Field label="Environment"><select name="account-environment" autoComplete="off" value={accountForm.environment} onChange={(e) => setAccountForm({ ...accountForm, environment: e.target.value })}><option>demo</option><option>live</option></select></Field>
                <Field label="Broker Type"><select name="broker-type" autoComplete="off" value={accountForm.broker_type} onChange={(e) => setAccountForm({ ...accountForm, broker_type: e.target.value })}><option>auto</option><option>deriv</option><option>weltrade</option><option>metals</option><option>forex</option></select></Field>
              </div>
              <Field label="Terminal Path"><input name="terminal-path" autoComplete="off" spellCheck={false} value={accountForm.terminal_path} onChange={(e) => setAccountForm({ ...accountForm, terminal_path: e.target.value })} /></Field>
              <Field label="Terminal Data Path"><input name="terminal-data-path" autoComplete="off" spellCheck={false} value={accountForm.data_path} onChange={(e) => setAccountForm({ ...accountForm, data_path: e.target.value })} /></Field>
              <Field label="MCP URL"><input name="mcp-url" type="url" autoComplete="off" spellCheck={false} value={accountForm.mcp_url} onChange={(e) => setAccountForm({ ...accountForm, mcp_url: e.target.value })} /></Field>
              <Field label="MCP API Key" hint="Write-only secret stored locally."><input name="mcp-api-key" type="password" autoComplete="new-password" value={accountForm.mcp_api_key} onChange={(e) => setAccountForm({ ...accountForm, mcp_api_key: e.target.value })} /></Field>
              <Field label="Trading Password" hint="Prefer terminal-saved credentials where possible."><input name="trading-password" type="password" autoComplete="new-password" value={accountForm.password} onChange={(e) => setAccountForm({ ...accountForm, password: e.target.value })} /></Field>
              <button type="submit" className="primary" disabled={busy === 'create-account'}>{busy === 'create-account' ? 'Saving…' : 'Save Account'}</button>
            </form>
          </section>
        )}

        {tab === 'mt5link' && <MT5LinkPage accounts={accounts} />}

        {tab === 'bots' && (
          <section className="two-column" aria-label="Bot configuration">
            <AutonomousTradingControl
              autonomy={autonomy}
              bots={bots}
              accounts={accounts}
              busy={busy}
              onStart={startAutonomousTrading}
              onPause={pauseAutonomousTrading}
              onChangeLevel={changeBotAutonomyLevel}
            />
            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Bot Profiles</h2>
                  <p>Guarded strategy configurations and runtime controls.</p>
                </div>
                <Pill>{bots.length}</Pill>
              </div>
              <div className="bot-list">
                {bots.map((bot) => (
                  <article className="bot-card" key={bot.id}>
                    <div className="bot-main">
                      <div className="bot-title-row">
                        <h3>{bot.name}</h3>
                        <Pill tone={toneForStatus(bot.status)}>{bot.status}</Pill>
                        {eaBridgeState(bot) && <Pill tone={eaBridgeState(bot).tone}>{eaBridgeState(bot).text}</Pill>}
                      </div>
                      <p translate="no">{bot.symbols.join(' · ')} — {bot.timeframe} · {bot.strategy_mode || 'adaptive'}</p>
                      {bot.symbol_profile?.notes?.map((note) => (
                        <p key={note} className="muted-text"><small>{note}</small></p>
                      ))}
                      <div className="metric-strip" role="group" aria-label="Bot risk limits">
                        <span>Risk <strong>{bot.max_risk_percent}%</strong></span>
                        <span>Autonomy <strong>{bot.autonomy_level || 'full-autonomous'}</strong></span>
                        <span>ATR stop/target <strong>{bot.effective_atr_stop_mult || '—'}× / {bot.effective_atr_target_mult || '—'}×</strong></span>
                        <span>Daily loss <strong>{bot.max_daily_loss_percent}%</strong></span>
                        <span>Positions <strong>{bot.max_positions}</strong></span>
                        <span>Max hold <strong>{formatHoldHours(bot.max_position_hold_hours ?? 4320)}</strong></span>
                      </div>
                    </div>
                    <div className="bot-actions">
                      <button type="button" disabled={bot.status === 'running' || busy === `start-${bot.id}`} onClick={() => runAction(`start-${bot.id}`, () => api.post(`/api/bots/${bot.id}/start`), `Start requested for ${bot.name}.`)}>{busy === `start-${bot.id}` ? 'Starting…' : 'Start'}</button>
                      <button type="button" disabled={bot.status !== 'running' || busy === `stop-${bot.id}`} onClick={() => runAction(`stop-${bot.id}`, () => api.post(`/api/bots/${bot.id}/stop`), `Stop requested for ${bot.name}.`)}>{busy === `stop-${bot.id}` ? 'Stopping…' : 'Stop'}</button>
                      <button type="button" className="danger" disabled={bot.status === 'halted' || busy === `halt-${bot.id}`} onClick={() => haltBot(bot)}>{busy === `halt-${bot.id}` ? 'Halting…' : 'Halt'}</button>
                    </div>
                  </article>
                ))}
                {!bots.length && <EmptyState title="No bots configured">Create a guarded profile to define symbols, timeframes, and hard risk limits.</EmptyState>}
              </div>

              <div className="panel-header gate-feed-heading">
                <div>
                  <h2>Live Trade Gates</h2>
                  <p>Why each configured symbol did or did not trade on the latest closed-bar evaluation.</p>
                </div>
                <Pill tone={gateStatuses.length ? 'good' : 'muted'}>{gateStatuses.length || 'waiting'}</Pill>
              </div>
              {gateStatuses.length ? (
                <div className="decision-list compact-list" aria-label="Live trade gate reasons">
                  {gateStatuses.map((gate) => (
                    <article key={gate.symbol}>
                      <div className="record-heading">
                        <strong translate="no">{gate.symbol}</strong>
                        <Pill tone={toneForGate(gate.reason)}>{gate.reason || 'unknown'}</Pill>
                      </div>
                      <small translate="no">{gate.setup && gate.setup !== gate.reason ? `${gate.setup} · ` : ''}{gate.updated || 'status time unavailable'}</small>
                      <div className="metric-strip" role="group" aria-label={`${gate.symbol} gate metrics`}>
                        <span>Spread <strong>{gate.spread_points == null ? '—' : `${formatNumber(gate.spread_points, 1)} pts`}</strong></span>
                        <span>ATR ratio <strong>{formatNumber(gate.atr_ratio, 2)}</strong></span>
                      </div>
                    </article>
                  ))}
                </div>
              ) : (
                <EmptyState title="No gate reasons yet">Attach the updated expert advisor. It reports the latest closed-bar decision checklist in the status file.</EmptyState>
              )}
            </section>

            <form className="panel form" onSubmit={createBot}>
              <div className="panel-header">
                <div>
                  <h2>Create Adaptive Bot</h2>
                  <p>Risk limits are enforced outside the AI layer.</p>
                </div>
                <Pill tone="good">Guarded</Pill>
              </div>
              <Field label="Name"><input required name="bot-name" autoComplete="off" spellCheck={false} value={botForm.name} onChange={(e) => setBotForm({ ...botForm, name: e.target.value })} /></Field>
              <Field label="Account"><select name="bot-account" autoComplete="off" value={botForm.account_id} onChange={(e) => setBotForm({ ...botForm, account_id: e.target.value })}><option value="">Unassigned</option>{accounts.map((account) => <option key={account.id} value={account.id}>{account.label} ({account.login})</option>)}</select></Field>
              <Field label="Symbols, Comma Separated"><input name="bot-symbols" autoComplete="off" spellCheck={false} value={botForm.symbols} onChange={(e) => setBotForm({ ...botForm, symbols: e.target.value })} /></Field>
              <Field label="Holding Horizon" hint="Multi-day and multi-month presets use a native MT5 execution timeframe plus a hard time exit. They are not fake custom chart periods.">
                <select name="holding-horizon" autoComplete="off" value={holdingHorizon} onChange={(e) => applyHorizonPreset(e.target.value)}>
                  <option value="custom">Custom native timeframe</option>
                  {horizonPresets.map((preset) => <option key={preset.id} value={preset.id}>{preset.label} — {preset.timeframe}, {formatHoldHours(preset.max_position_hold_hours)}</option>)}
                </select>
              </Field>
              <div className="form-row">
                <Field label="Timeframe"><select name="bot-timeframe" autoComplete="off" value={botForm.timeframe} onChange={(e) => { setHoldingHorizon('custom'); setBotForm({ ...botForm, timeframe: e.target.value }) }}>{EXECUTION_TIMEFRAMES.map((tf) => <option key={tf}>{tf}</option>)}</select></Field>
                <Field label="Max Positions"><input name="max-positions" type="number" min="1" max="8" autoComplete="off" value={botForm.max_positions} onChange={(e) => setBotForm({ ...botForm, max_positions: e.target.value })} /></Field>
              </div>
              <div className="form-row form-row-single">
                <Field label="Strategy Mode" className="field-hint-aside" hint="Scalp flattens positions shortly before the daily session close to reduce overnight gap risk. Adaptive does this automatically on M30 and lower; swing relies on longer timeframes and the maximum hold period. Micro-scalp is the small-account guerrilla mode: tight ATR stops, fast targets, forced time exits, cost-aware spread gates — and it permits risk levels that can destroy a small account in a handful of losses."><select name="strategy-mode" autoComplete="off" value={botForm.strategy_mode} onChange={(e) => { setHoldingHorizon('custom'); setBotForm({ ...botForm, strategy_mode: e.target.value }) }}><option value="adaptive">Adaptive</option><option value="scalp">Scalp</option><option value="swing">Swing</option><option value="micro-scalp">Micro-scalp (small accounts)</option></select></Field>
              </div>
              <div className="form-row form-row-single">
                <Field label="Autonomy Level" hint={AUTONOMY_LEVEL_HINT}><select name="autonomy-level" autoComplete="off" value={normalizeAutonomyLevel(botForm.autonomy_level)} onChange={(e) => setBotForm({ ...botForm, autonomy_level: e.target.value })}>{AUTONOMY_LEVEL_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></Field>
              </div>
              <div className="form-row">
                <Field label="Stop ATR ×" hint="0 uses the strategy-mode default: 2.2 for standard modes or 0.7 for micro-scalp."><input name="atr-stop-mult" type="number" step="0.1" min="0" max="5" inputMode="decimal" autoComplete="off" value={botForm.atr_stop_mult} onChange={(e) => setBotForm({ ...botForm, atr_stop_mult: e.target.value })} /></Field>
                <Field label="Target ATR ×" hint="0 uses the strategy-mode default: 3.2 for standard modes or 0.8 for micro-scalp."><input name="atr-target-mult" type="number" step="0.1" min="0" max="5" inputMode="decimal" autoComplete="off" value={botForm.atr_target_mult} onChange={(e) => setBotForm({ ...botForm, atr_target_mult: e.target.value })} /></Field>
              </div>
              <div className="form-row">
                <Field label="Risk per Trade %" hint={botForm.strategy_mode === 'micro-scalp' ? 'Micro-scalp permits up to 30% per trade. That is the point of the mode — and the danger.' : 'Hard ceiling 5% outside micro-scalp mode.'}><input name="risk-per-trade" type="number" step="0.1" min="0.1" max={botForm.strategy_mode === 'micro-scalp' ? '30' : '5'} inputMode="decimal" autoComplete="off" value={botForm.max_risk_percent} onChange={(e) => setBotForm({ ...botForm, max_risk_percent: e.target.value })} /></Field>
                <Field label="Max Spread Points"><input name="max-spread" type="number" inputMode="numeric" autoComplete="off" value={botForm.max_spread_points} onChange={(e) => setBotForm({ ...botForm, max_spread_points: e.target.value })} /></Field>
              </div>
              <div className="form-row">
                <Field label="Daily Loss %"><input name="daily-loss" type="number" step="0.5" inputMode="decimal" autoComplete="off" value={botForm.max_daily_loss_percent} onChange={(e) => setBotForm({ ...botForm, max_daily_loss_percent: e.target.value })} /></Field>
                <Field label="Drawdown %"><input name="drawdown" type="number" step="0.5" inputMode="decimal" autoComplete="off" value={botForm.max_drawdown_percent} onChange={(e) => setBotForm({ ...botForm, max_drawdown_percent: e.target.value })} /></Field>
                <Field label="Float Shield %" hint="Blocks new entries while floating loss exceeds this share of the balance. On micro accounts the default 1.5% can be a few cents — calibrate deliberately."><input name="float-shield" type="number" step="0.5" inputMode="decimal" autoComplete="off" value={botForm.float_shield_percent} onChange={(e) => setBotForm({ ...botForm, float_shield_percent: e.target.value })} /></Field>
              </div>
              <div className="form-row form-row-single">
                <Field label="Max Hold Hours" hint="4320 hours is the hard six-month cap; time exits cannot be disabled."><input name="max-hold-hours" type="number" min="1" max="4320" inputMode="numeric" autoComplete="off" value={botForm.max_position_hold_hours} onChange={(e) => { setHoldingHorizon('custom'); setBotForm({ ...botForm, max_position_hold_hours: e.target.value }) }} /></Field>
              </div>
              {botForm.strategy_mode === 'micro-scalp' && (
                <div className="micro-scalp-warning" role="alert">
                  <strong>Micro-scalp ruin math — read before enabling.</strong>
                  <p>At 30% risk per trade: 3 consecutive losses cost 66% of the account, 5 losses cost 83%. At 10% risk: 3 losses cost 27%. Losing streaks of 10+ are normal in scalping even with a genuine edge — out-of-sample testing on real XAUUSD data produced a 15-trade losing streak with a profitable system. This mode is for disposable working capital only, on micro-contract symbols (XAUUSDmicro, forex micro), never rent money.</p>
                  <label className="ack-row">
                    <input type="checkbox" checked={Boolean(botForm.micro_scalp_ack)} onChange={(e) => setBotForm({ ...botForm, micro_scalp_ack: e.target.checked })} />
                    <span>I understand micro-scalp can lose most or all of this account, and I accept that risk explicitly.</span>
                  </label>
                </div>
              )}
              <button type="submit" className="primary" disabled={busy === 'create-bot' || (botForm.strategy_mode === 'micro-scalp' && !botForm.micro_scalp_ack)}>{busy === 'create-bot' ? 'Creating…' : 'Create Bot'}</button>
            </form>
          </section>
        )}

        {tab === 'events' && (
          <>
          <section className="two-column" aria-label="Volatile event trading controls">
            <div className="stack">
              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Volatile USD Events</h2>
                    <p>NFP, CPI, FOMC, and other supported high-impact releases. No event is armed unless you opt in or approve it.</p>
                  </div>
                  <Pill tone="warn">Manual only</Pill>
                </div>
                <div className="decision-list">
                  {volatileEvents.map((item) => {
                    const key = volatileEventKey(item)
                    const linkedApprovals = activeEventApprovals.filter((approval) => approval.event_source === item.source && approval.event_id === item.event_id)
                    return (
                      <article key={key} className={key === eventForm.event_key ? 'selected-record' : ''}>
                        <div className="record-heading">
                          <strong>{item.title}</strong>
                          <Pill tone={item.event_type === 'nfp' ? 'warn' : item.phase === 'expired' ? 'muted' : 'neutral'}>{item.event_label}</Pill>
                        </div>
                        <small>{formatEventTime(item.timestamp)} · phase {item.phase} · USD bias {item.usd_bias}</small>
                        <div className="metric-strip" role="group" aria-label="Event expectations">
                          <span>Forecast <strong>{item.forecast ?? '—'}</strong></span>
                          <span>Previous <strong>{item.previous ?? '—'}</strong></span>
                          <span>Actual <strong>{item.actual ?? 'pending'}</strong></span>
                        </div>
                        <p>{item.summary}</p>
                        <div className="button-row">
                          <button type="button" onClick={() => updateEventForm({ event_key: key })}>{key === eventForm.event_key ? 'Selected' : 'Select Event'}</button>
                          {linkedApprovals.length > 0 && <Pill tone="good">{linkedApprovals.length} approval{linkedApprovals.length === 1 ? '' : 's'}</Pill>}
                        </div>
                      </article>
                    )
                  })}
                  {!volatileEvents.length && <EmptyState title="No volatile events loaded">Refresh the economic calendar or run training ingestion with calendar data enabled.</EmptyState>}
                </div>
              </section>

              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Explicit Approvals</h2>
                    <p>Event-specific manual approvals and explicit blocks.</p>
                  </div>
                  <Pill>{eventApprovals.length}</Pill>
                </div>
                <div className="decision-list">
                  {eventApprovals.map((approval) => (
                    <article key={approval.id}>
                      <div className="record-heading">
                        <strong>{approval.event_title}</strong>
                        <Pill tone={approval.approved && !approval.revoked_at ? 'good' : 'bad'}>{approval.approved && !approval.revoked_at ? 'approved' : 'revoked'}</Pill>
                      </div>
                      <small>{formatEventTime(approval.event_timestamp)} · {approval.symbol} · risk {approval.risk_percent}% · spread cap {approval.max_spread_points}</small>
                      <p>{approval.explanation}</p>
                      {approval.approved && !approval.revoked_at && <button type="button" className="danger" onClick={() => revokeVolatileEvent(approval)}>Revoke</button>}
                    </article>
                  ))}
                  {!eventApprovals.length && <EmptyState title="No approvals yet">Review an event analysis before creating the first explicit approval.</EmptyState>}
                </div>
              </section>
            </div>

            <div className="stack">
              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Configuration Opt-In</h2>
                    <p>Manual bot-level switch for future supported high-impact USD events.</p>
                  </div>
                  <Pill tone="warn">Off by default</Pill>
                </div>
                <div className="decision-list">
                  {bots.map((bot) => (
                    <article key={bot.id}>
                      <div className="record-heading">
                        <strong>{bot.name}</strong>
                        <Pill tone={bot.volatile_events_enabled ? 'warn' : 'muted'}>{bot.volatile_events_enabled ? 'config enabled' : 'config off'}</Pill>
                      </div>
                      <small>{bot.symbols.join(' · ')} · event risk cap {bot.volatile_event_risk_percent}% · spread cap {bot.volatile_event_max_spread_points} · phase {bot.runtime?.event_phase || 'off'}</small>
                      <p>{bot.volatile_events_enabled ? 'Future supported USD events can be armed because you manually enabled this configuration.' : 'This bot cannot use volatile-event mode unless you enable this configuration or approve a specific event.'}</p>
                      <button type="button" className={bot.volatile_events_enabled ? 'danger' : 'primary'} onClick={() => toggleVolatileConfiguration(bot)}>{bot.volatile_events_enabled ? 'Disable Configuration' : 'Enable in Configuration'}</button>
                    </article>
                  ))}
                  {!bots.length && <EmptyState title="No bots configured">Create a bot before enabling event trading.</EmptyState>}
                </div>
              </section>

              <form className="panel form" onSubmit={(event) => { event.preventDefault(); reviewEventAnalysis() }}>
                <div className="panel-header">
                  <div>
                    <h2>Analysis-Backed Approval</h2>
                    <p>Review the deterministic plan first. Approval is specific to one bot, one event, and one symbol.</p>
                  </div>
                  <Pill tone="danger">Explicit consent</Pill>
                </div>
                <Field label="Bot"><select name="event-bot" autoComplete="off" value={eventForm.bot_id} onChange={(e) => updateEventForm({ bot_id: e.target.value })}>{bots.map((bot) => <option key={bot.id} value={bot.id}>{bot.name}</option>)}</select></Field>
                <Field label="Volatile Event"><select name="volatile-event" autoComplete="off" value={eventForm.event_key} onChange={(e) => updateEventForm({ event_key: e.target.value })}>{volatileEvents.map((item) => <option key={volatileEventKey(item)} value={volatileEventKey(item)}>{item.title} — {formatEventTime(item.timestamp)}</option>)}</select></Field>
                <div className="form-row">
                  <Field label="Symbol"><select name="event-symbol" autoComplete="off" value={eventForm.symbol} onChange={(e) => updateEventForm({ symbol: e.target.value })}>{['XAUUSD', 'EURUSD', 'GBPUSD', 'USDJPY', 'USDCAD', 'USDCHF', 'AUDUSD', 'NZDUSD'].map((symbol) => <option key={symbol}>{symbol}</option>)}</select></Field>
                  <Field label="Event Risk Cap %"><input name="event-risk" type="number" step="0.05" min="0.05" max="2" inputMode="decimal" autoComplete="off" value={eventForm.risk_percent} onChange={(e) => updateEventForm({ risk_percent: e.target.value })} /></Field>
                </div>
                <Field label="Event Max Spread Points"><input name="event-spread" type="number" min="1" max="1000" inputMode="numeric" autoComplete="off" value={eventForm.max_spread_points} onChange={(e) => updateEventForm({ max_spread_points: e.target.value })} /></Field>
                <div className="button-row">
                  <button type="submit" className="primary" disabled={busy === 'review-event' || !eventForm.bot_id || !eventForm.event_key}>{busy === 'review-event' ? 'Reviewing…' : 'Review Analysis'}</button>
                  <button type="button" className="danger" disabled={!eventAnalysis || busy === 'approve-event'} onClick={approveSelectedVolatileEvent}>{busy === 'approve-event' ? 'Approving…' : 'Approve This Event'}</button>
                </div>
                {eventAnalysis && (
                  <article>
                    <div className="record-heading">
                      <strong>{selectedEvent?.title || 'Selected event'}</strong>
                      <Pill tone={eventAnalysis.tradable ? 'good' : 'warn'}>{eventAnalysis.tradable ? 'tradable now' : 'not active yet'}</Pill>
                    </div>
                    <dl className="kv">
                      <div><dt>Phase</dt><dd>{eventAnalysis.phase}</dd></div>
                      <div><dt>USD bias</dt><dd>{eventAnalysis.usd_bias}</dd></div>
                      <div><dt>Mapped direction</dt><dd>{eventAnalysis.symbol_direction}</dd></div>
                      <div><dt>Confidence</dt><dd>{formatPercent((eventAnalysis.confidence ?? 0) * 100)}</dd></div>
                    </dl>
                    {eventAnalysis.historical_reactions?.available ? (
                      <>
                        <div className="metric-strip" role="group" aria-label="Historical event reaction evidence">
                          <span>Samples <strong>{eventAnalysis.historical_reactions.samples}</strong></span>
                          <span>Direction hit rate <strong>{formatPercent(eventAnalysis.historical_reactions.hit_rate)}</strong></span>
                          <span>Median 2h favorable <strong>{formatPercent(eventAnalysis.historical_reactions.median_favorable_end_pct, true)}</strong></span>
                          <span>Median 2h range <strong>{formatPercent(eventAnalysis.historical_reactions.median_range_pct)}</strong></span>
                        </div>
                        <p className="muted-text">{eventAnalysis.historical_reactions.summary}</p>
                      </>
                    ) : (
                      <p className="muted-text">{eventAnalysis.historical_reactions?.summary || 'Historical reaction evidence is unavailable for this event.'}</p>
                    )}
                    <p>{eventAnalysis.explanation}</p>
                    {(eventAnalysis.warnings || []).map((warning) => <p className="muted-text" key={warning}>{warning}</p>)}
                  </article>
                )}
                <p className="muted-text">Even after approval or configuration opt-in, the EA remains neutral until actual/forecast data produces a USD bias. It then uses reduced risk, a tighter spread cap, one position, and the normal closed-bar setup. Profit is not guaranteed.</p>
              </form>
            </div>
          </section>

          <section className="page-grid events-evidence" aria-label="Volatile event outcome evidence">
            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Event Profit Evidence</h2>
                  <p>Real account outcomes attributed to approved volatile-event windows. This measures results; it does not prove a future edge.</p>
                </div>
                <Pill tone={signedTone(eventOutcomes?.totals?.net_profit)}>{eventOutcomes?.totals?.events_with_trades || 0} events with trades</Pill>
              </div>
              <div className="stats-grid">
                <Card title="Event Net Profit" value={formatSignedAccountMoney(eventOutcomes?.totals?.net_profit)} detail="tagged plus time-window-inferred trades" tone={signedTone(eventOutcomes?.totals?.net_profit)} />
                <Card title="Tagged Trades" value={eventOutcomes?.totals?.tagged_trades ?? '—'} detail="exact |EV order-comment attribution" />
                <Card title="Wins" value={eventOutcomes?.totals?.wins ?? '—'} detail={`${eventOutcomes?.totals?.losses ?? 0} losses`} />
                <Card title="Trades Report" value={eventOutcomes?.available ? 'Live' : 'Unavailable'} detail={eventOutcomes?.available ? 'terminal history loaded' : 'waiting for EA report'} tone={eventOutcomes?.available ? 'good' : 'warn'} />
              </div>
              {eventOutcomes?.note && <p className="muted-text">{eventOutcomes.note}</p>}
              <div className="decision-list">
                {(eventOutcomes?.events || []).filter((item) => item.tagged?.trades || item.window_inferred?.trades).map((item) => (
                  <article key={`${item.event_source}:${item.event_id}`}>
                    <div className="record-heading">
                      <strong>{item.event_title}</strong>
                      <Pill tone={signedTone(item.net_profit)}>{formatSignedAccountMoney(item.net_profit)}</Pill>
                    </div>
                    <small>{formatEventTime(item.event_timestamp)} · {item.symbol} · tagged {item.tagged?.trades || 0} · inferred {item.window_inferred?.trades || 0}</small>
                    <div className="metric-strip" role="group" aria-label="Event outcome breakdown">
                      <span>Tagged net <strong>{formatSignedAccountMoney(item.tagged?.net_profit)}</strong></span>
                      <span>Inferred net <strong>{formatSignedAccountMoney(item.window_inferred?.net_profit)}</strong></span>
                      <span>Wins/Losses <strong>{(item.tagged?.wins || 0) + (item.window_inferred?.wins || 0)}/{(item.tagged?.losses || 0) + (item.window_inferred?.losses || 0)}</strong></span>
                    </div>
                  </article>
                ))}
                {eventOutcomes && !(eventOutcomes.events || []).some((item) => item.tagged?.trades || item.window_inferred?.trades) && <EmptyState title="No event trades attributed yet">Approved events have not produced attributed trades in the EA report.</EmptyState>}
              </div>
            </section>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Event Gate Backtests</h2>
                  <p>Small-sample mechanics validation for the NFP/event gate. These reports validate behavior; they do not prove a profitable event edge.</p>
                </div>
                <Pill tone={positiveEventGateReports ? 'warn' : 'bad'}>{positiveEventGateReports}/{eventGateReports.length || 0} positive</Pill>
              </div>
              <div className="stats-grid">
                <Card title="Best Reported Net" value={formatSignedAccountMoney(bestEventGateReport?.net_profit)} detail={bestEventGateReport ? bestEventGateReport.id : 'No event-gate report'} tone={signedTone(bestEventGateReport?.net_profit)} />
                <Card title="Validation Reports" value={eventGateReports.length || '—'} detail="includes overlapping mechanics variants; do not sum them" />
                <Card title="Event Edge" value="Unproven" detail="samples are small, mixed, and mostly negative" tone="warn" />
              </div>
              {eventGateReports.length ? (
                <div className="table-wrap">
                  <table>
                    <caption>Volatile-event gate Strategy Tester evidence; overlapping variants are not additive</caption>
                    <thead>
                      <tr><th scope="col">Report</th><th scope="col">Net Profit</th><th scope="col">PF</th><th scope="col">Trades</th><th scope="col">Window</th></tr>
                    </thead>
                    <tbody>
                      {eventGateReports.map((report) => (
                        <tr key={report.id}>
                          <td data-label="Report" translate="no"><strong>{report.id}</strong><br /><small>{report.symbol} {report.timeframe}</small></td>
                          <td data-label="Net Profit" className={report.net_profit >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(report.net_profit)}</td>
                          <td data-label="PF">{report.profit_factor ?? '—'}</td>
                          <td data-label="Trades">{report.total_trades ?? '—'}</td>
                          <td data-label="Window" translate="no"><small>{report.date_from} → {report.date_to}</small></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <EmptyState title="No event-gate backtests found">Run event-gate validation before relying on volatile-event trading.</EmptyState>}
            </section>
          </section>
          </>
        )}

        {tab === 'ai' && (
          <section className="two-column" aria-label="AI governor">
            <div className="stack">
            <form className="panel form" onSubmit={analyze}>
              <div className="panel-header">
                <div>
                  <h2>Market Analysis</h2>
                  <p>Generate a bounded decision from public context.</p>
                </div>
                <Pill tone="warn">Bounded autonomy</Pill>
              </div>
              <Field label="Bot"><select name="analysis-bot" autoComplete="off" value={aiForm.bot_id} onChange={(e) => setAiForm({ ...aiForm, bot_id: e.target.value })}><option value="">Analysis only</option>{bots.map((bot) => <option key={bot.id} value={bot.id}>{bot.name} — {normalizeAutonomyLevel(bot.autonomy_level)}</option>)}</select></Field>
              <div className="form-row">
                <Field label="Symbol"><input name="analysis-symbol" autoComplete="off" spellCheck={false} value={aiForm.symbol} onChange={(e) => setAiForm({ ...aiForm, symbol: e.target.value })} /></Field>
                <Field label="Timeframe"><select name="analysis-timeframe" autoComplete="off" value={aiForm.timeframe} onChange={(e) => setAiForm({ ...aiForm, timeframe: e.target.value })}>{EXECUTION_TIMEFRAMES.map((tf) => <option key={tf}>{tf}</option>)}</select></Field>
              </div>
              <Field label="Public News, Economic, or Market Context" hint="Paste public headlines, calendar events, or observations."><textarea name="market-context" rows="9" autoComplete="off" spellCheck={true} value={aiForm.context} onChange={(e) => setAiForm({ ...aiForm, context: e.target.value })} /></Field>
              <label className="checkbox"><input type="checkbox" checked={aiForm.apply} onChange={(e) => setAiForm({ ...aiForm, apply: e.target.checked })} /> <span>Apply resulting bias and risk multiplier to the selected running bot</span></label>
              {aiForm.apply && aiForm.bot_id && (
                <Field label="Apply at autonomy" hint="Also moves the bot to this rung of the autonomy ladder. Full autonomy lets the EA trade its own deterministic analysis inside the hard risk limits.">
                  <select name="analysis-autonomy" autoComplete="off" value={aiForm.autonomy_level} onChange={(e) => setAiForm({ ...aiForm, autonomy_level: e.target.value })}>
                    <option value="">Keep current ({normalizeAutonomyLevel(bots.find((bot) => String(bot.id) === String(aiForm.bot_id))?.autonomy_level)})</option>
                    {AUTONOMY_LEVEL_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                  </select>
                </Field>
              )}
              <button type="submit" className="primary" disabled={busy === 'analyze'}>{busy === 'analyze' ? 'Analyzing…' : 'Analyze Market Context'}</button>
              <p className="muted-text">Deterministic limits apply regardless of provider. The embedded rules engine takes over whenever the external provider is unconfigured or its output fails validation.</p>
            </form>

            <form className="panel form" onSubmit={saveAiConfig}>
              <div className="panel-header">
                <div>
                  <h2>AI Provider</h2>
                  <p>Provider-independent analysis. Keys are DPAPI-encrypted and never returned by the API.</p>
                </div>
                <Pill tone={aiStatus?.external_ai_configured ? 'good' : 'muted'}>{aiStatus?.external_ai_configured && aiStatus.provider ? `${aiStatus.provider.provider}/${aiStatus.provider.model}` : 'embedded rules'}</Pill>
              </div>
              <Field label="Provider" hint={selectedAiPreset.has_stored_key ? 'An API key is already stored for this provider.' : selectedAiPreset.needs_key === false ? 'Runs locally — no API key needed.' : 'Requires an API key.'}>
                <select name="ai-provider" autoComplete="off" value={aiConfigForm.provider} onChange={(e) => setAiConfigForm({ ...aiConfigForm, provider: e.target.value })}>
                  {aiProviders.map((preset) => <option key={preset.name} value={preset.name}>{preset.name}{preset.has_stored_key ? ' — key saved' : ''}</option>)}
                </select>
              </Field>
              <Field label="Model" hint={`Free text — any model id the provider serves. Leave blank for the preset default${selectedAiPreset.default_model ? `: ${selectedAiPreset.default_model}` : ''}.`}>
                <input name="ai-model" autoComplete="off" spellCheck={false} list="ai-model-suggestions" value={aiConfigForm.model} onChange={(e) => setAiConfigForm({ ...aiConfigForm, model: e.target.value })} />
                <datalist id="ai-model-suggestions">{(selectedAiPreset.models || []).map((model) => <option key={model} value={model} />)}</datalist>
              </Field>
              <Field label="Base URL Override" hint="Only needed for custom or self-hosted endpoints."><input name="ai-base-url" autoComplete="off" spellCheck={false} placeholder={selectedAiPreset.base_url || ''} value={aiConfigForm.base_url} onChange={(e) => setAiConfigForm({ ...aiConfigForm, base_url: e.target.value })} /></Field>
              <Field label="API Key" hint={selectedAiPreset.needs_key === false ? 'Not needed for local servers — leave blank.' : 'Leave blank to keep the currently stored key.'}><input name="ai-api-key" type="password" autoComplete="off" value={aiConfigForm.api_key} onChange={(e) => setAiConfigForm({ ...aiConfigForm, api_key: e.target.value })} /></Field>
              <div className="button-row">
                <button type="submit" className="primary" disabled={busy === 'save-ai-config'}>{busy === 'save-ai-config' ? 'Saving…' : 'Save Provider'}</button>
                <button type="button" className="danger" disabled={busy === 'clear-ai-config' || !aiStatus?.external_ai_configured} onClick={clearAiConfig}>{busy === 'clear-ai-config' ? 'Disabling…' : 'Disable External AI'}</button>
              </div>
              <p className="muted-text">Environment variables AI_PROVIDER, AI_MODEL, AI_BASE_URL and AI_API_KEY (or provider-specific keys) also work and take precedence over blank settings.</p>
            </form>
            </div>

            <div className="stack">
            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Decision Log</h2>
                  <p>Recent analysis outcomes and applied constraints.</p>
                </div>
                <Pill>{decisions.length}</Pill>
              </div>
              <div className="decision-list">
                {decisions.map((decision) => (
                  <article key={decision.id}>
                    <div className="record-heading"><strong>{decision.action}</strong><Pill tone={decision.risk_multiplier === 0 ? 'bad' : decision.risk_multiplier < 0.6 ? 'warn' : 'good'}>Risk ×{decision.risk_multiplier}</Pill></div>
                    <small>{decision.symbol} · Confidence {decision.confidence} · {formatEventTime(decision.created_at)}</small>
                    <div className="metric-strip" role="group" aria-label="Decision engine and outcome">
                      <span>Engine <strong>{decision.fallback ? 'fallback rules' : decision.provider ? `${decision.provider}/${decision.model}` : 'embedded rules'}</strong></span>
                      {decision.prediction_target && <span>Contract <strong>{decision.prediction_target}{decision.prediction_horizon_bars ? ` · ${decision.prediction_horizon_bars} bars` : ''}</strong></span>}
                      {decision.execution_owner && <span>Entry/exit owner <strong>{decision.execution_owner}</strong></span>}
                      {decision.expected_round_trip_cost_pct != null && <span>Expected cost <strong>{decision.expected_round_trip_cost_pct}%</strong></span>}
                      {decision.outcome_return_pct != null && <span>Forward <strong>{decision.outcome_return_pct}%</strong></span>}
                      {decision.outcome_cost_adjusted_return_pct != null && <span>Cost-adjusted <strong>{decision.outcome_cost_adjusted_return_pct}%</strong></span>}
                      {decision.outcome_direction_correct != null && <span>Direction <strong>{decision.outcome_direction_correct ? 'hit' : 'miss'}</strong></span>}
                    </div>
                    <p>{decision.rationale}</p>
                  </article>
                ))}
                {!decisions.length && <EmptyState title="No AI decisions yet">Run an analysis to create the first bounded market decision.</EmptyState>}
              </div>
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Engine Scorecard</h2>
                  <p>Outcome evidence per engine. Forward returns are facts, not proof of profit.</p>
                </div>
                <Pill>{aiScorecard.length}</Pill>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th scope="col">Engine</th><th scope="col">Decisions</th><th scope="col">Fallbacks</th><th scope="col">Avg Forward</th><th scope="col">Direction Hits</th></tr>
                  </thead>
                  <tbody>
                    {aiScorecard.map((row) => (
                      <tr key={row.engine}>
                        <td data-label="Engine"><strong>{row.engine}</strong><small>{row.outcomes_evaluated} evaluated</small></td>
                        <td data-label="Decisions">{row.decisions}</td>
                        <td data-label="Fallbacks">{row.fallbacks}</td>
                        <td data-label="Avg Forward">{row.avg_forward_return_pct != null ? `${row.avg_forward_return_pct}%` : '—'}</td>
                        <td data-label="Direction Hits">{row.directional_hits + row.directional_misses > 0 ? `${row.directional_hits}/${row.directional_hits + row.directional_misses}` : '—'}</td>
                      </tr>
                    ))}
                    {!aiScorecard.length && <tr><td colSpan="5"><EmptyState title="No scorecard data yet">Run analyses and ingest market bars; outcomes evaluate automatically every few minutes.</EmptyState></td></tr>}
                  </tbody>
                </table>
              </div>
            </section>
            </div>
          </section>
        )}

        {tab === 'training' && (
          <section className="training-layout" aria-label="Machine learning research and training">
            <section className="panel training-coverage">
              <div className="panel-header">
                <div>
                  <h2>Data Coverage</h2>
                  <p>Stored public market, macro, positioning, and calendar datasets.</p>
                </div>
                <Pill tone={marketCoverage.length ? 'good' : 'muted'}>{marketCoverage.length} series</Pill>
              </div>
              {marketCoverage.length ? (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr><th scope="col">Source</th><th scope="col">Instrument</th><th scope="col">Bars</th><th scope="col">Window</th></tr>
                    </thead>
                    <tbody>
                      {marketCoverage.slice(0, 8).map((item) => (
                        <tr key={`${item.source}-${item.symbol}-${item.timeframe}`}>
                          <td data-label="Source"><strong>{item.source}</strong><small translate="no">{item.source_symbol}</small></td>
                          <td data-label="Instrument" translate="no">{item.symbol} {item.timeframe}</td>
                          <td data-label="Bars">{item.bars}</td>
                          <td data-label="Window"><small translate="no">{item.first_timestamp?.slice(0, 10)} → {item.latest_timestamp?.slice(0, 10)}</small></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <EmptyState title="No market data ingested">Run ingestion to build the first local research dataset.</EmptyState>}
              <div className="metric-strip" role="group" aria-label="Fundamental dataset coverage">
                <span>Macro series <strong>{macroCoverage.length}</strong></span>
                <span>Calendar feeds <strong>{calendarCoverage.length}</strong></span>
                <span>TA-Lib <strong>{trainingStatus?.packages?.['TA-Lib'] || 'missing'}</strong></span>
              </div>
            </section>

            <MLKnowledgeHub
              defaultSymbol={trainingForm.symbol}
              defaultTimeframe={trainingForm.timeframe}
              onDatasetChanged={load}
            />

            <section className="panel training-validation">
              <div className="panel-header">
                <div>
                  <h2>Latest Validation Evidence</h2>
                  <p>Walk-forward research metrics with simple cost stress; not an execution backtest.</p>
                </div>
                <Pill tone={latestTrainingRun?.status === 'completed' ? 'good' : latestTrainingRun?.status === 'failed' ? 'bad' : 'muted'}>{latestTrainingRun?.status || 'none'}</Pill>
              </div>
              {latestTrainingRun ? (
                <>
                  <dl className="kv">
                    <div><dt>Dataset</dt><dd translate="no">{latestTrainingRun.symbol} {latestTrainingRun.timeframe} · {latestTrainingRun.source}</dd></div>
                    <div><dt>Rows</dt><dd>{latestTrainingRun.rows_total}</dd></div>
                    <div><dt>Window</dt><dd translate="no">{latestTrainingRun.data_start?.slice(0, 10)} → {latestTrainingRun.data_end?.slice(0, 10)}</dd></div>
                    <div><dt>Balanced accuracy</dt><dd>{formatPercent((latestTrainingAggregate.balanced_accuracy_mean ?? 0) * 100)}</dd></div>
                    <div><dt>ROC AUC</dt><dd>{latestTrainingAggregate.roc_auc_mean?.toFixed?.(3) ?? '—'}</dd></div>
                    <div><dt>Selective coverage</dt><dd>{formatPercent((latestTrainingAggregate.selective_coverage_mean ?? 0) * 100)}</dd></div>
                    <div><dt>Brier score</dt><dd>{formatNumber(latestTrainingAggregate.brier_score_mean, 4)}</dd></div>
                    <div><dt>Calibration error</dt><dd>{formatPercent((latestTrainingAggregate.calibration_error_mean ?? 0) * 100)}</dd></div>
                    <div><dt>Net @ 2 bp cost</dt><dd>{formatReturnBps(latestTrainingAggregate.selective_mean_net_after_2bp_cost_mean)}</dd></div>
                    <div><dt>Net @ 5 bp cost</dt><dd>{formatReturnBps(latestTrainingAggregate.selective_mean_net_after_5bp_cost_mean)}</dd></div>
                    <div><dt>Net @ 10 bp cost</dt><dd>{formatReturnBps(latestTrainingAggregate.selective_mean_net_after_10bp_cost_mean)}</dd></div>
                  </dl>
                  <div className="record-heading"><strong>Validation interpretation</strong><Pill tone={latestTrainingRun?.status === 'completed' ? (trainingEdgeEvidence ? 'warn' : 'bad') : 'muted'}>{latestTrainingRun?.status === 'completed' ? (trainingEdgeEvidence ? 'weak signal' : 'no edge') : 'pending'}</Pill></div>
                  <p className="muted-text">{trainingInterpretation}</p>
                  {latestTrainingRun.error && <p className="muted-text">{latestTrainingRun.error}</p>}
                  {topTrainingFeatures.length ? (
                    <div className="decision-list">
                      {topTrainingFeatures.slice(0, 6).map((feature) => (
                        <article key={feature.feature}>
                          <div className="record-heading"><strong translate="no">{feature.feature}</strong><Pill tone={feature.importance > 0 ? 'good' : 'neutral'}>{feature.importance >= 0 ? '+' : ''}{feature.importance.toFixed(4)}</Pill></div>
                          <small>Permutation importance, final validation fold</small>
                        </article>
                      ))}
                    </div>
                  ) : null}
                  <p className="muted-text">Cost stress uses fixed fractional assumptions and remains before exact spread, commission, slippage, and execution latency. These metrics are not proof of profitability.</p>
                </>
              ) : <EmptyState title="No trained model yet">Ingest data, then start a walk-forward training job.</EmptyState>}
            </section>

            <section className="panel training-registry" aria-label="Model governance registry">
              <div className="panel-header">
                <div>
                  <h2>Model Governance</h2>
                  <p>Versioned datasets plus shadow/research artifact status. Promotion here never activates live execution.</p>
                </div>
                <Pill tone={trainingRegistryChampionCount > 0 ? 'warn' : 'muted'}>{trainingRegistryChampionCount > 0 ? `${trainingRegistryChampionCount} shadow champion${trainingRegistryChampionCount === 1 ? '' : 's'}` : 'no champion'}</Pill>
              </div>
              <div className="metric-strip" role="group" aria-label="Model governance summary">
                <span>Artifacts <strong>{trainingRegistrySummary.artifacts || trainingRegistryItems.length}</strong></span>
                <span>Versioned datasets <strong>{trainingRegistrySummary.datasets || 0}</strong></span>
                <span>Latest dataset <strong translate="no">{trainingRegistrySummary.latest_dataset_at ? formatEventTime(trainingRegistrySummary.latest_dataset_at) : '—'}</strong></span>
              </div>
              {trainingRegistryItems.length ? (
                <div className="decision-list registry-list">
                  {trainingRegistryItems.slice(0, 6).map((item) => {
                    const validationSummary = item.validation_summary || {}
                    const outOfSample = validationSummary.out_of_sample || {}
                    const walkForward = validationSummary.walk_forward_aggregate || {}
                    const expectancy = validationSummary.expectancy_r ?? outOfSample.expectancy_r
                    const balancedAccuracy = walkForward.balanced_accuracy_mean
                    const evidence = validationSummary.trades ?? outOfSample.trades ?? outOfSample.oos_sample_size ?? validationSummary.folds ?? (balancedAccuracy !== undefined ? 'walk-forward' : '—')
                    const fileName = item.model_path ? item.model_path.split(/[\\/]/).pop() : 'artifact unavailable'
                    const status = item.status || 'shadow_candidate'
                    const reviewOpen = registryReview?.id === item.id
                    const reviewBusy = busy === `model-review-${item.id}`
                    const showPromote = status !== 'shadow_champion'
                    const canPromote = showPromote && Boolean(item.validation_edge)
                    const canReset = status !== 'shadow_candidate' || item.role !== 'challenger'
                    const canReject = !['rejected', 'retired'].includes(status)
                    const canRetire = status !== 'retired'
                    return (
                      <article key={item.id}>
                        <div className="record-heading">
                          <strong>{item.artifact_type || 'model'} · <span translate="no">{item.symbol || 'all'} {item.timeframe || ''}</span></strong>
                          <Pill tone={item.status === 'shadow_champion' ? 'warn' : item.status === 'rejected' ? 'bad' : item.status === 'retired' ? 'muted' : 'neutral'}>{(item.status || 'candidate').replace(/_/g, ' ')}</Pill>
                        </div>
                        <small title={item.model_path || ''} translate="no">{fileName} · {item.role || 'challenger'}</small>
                        <div className="metric-strip" role="group" aria-label="Artifact validation evidence">
                          <span>{item.artifact_type === 'scalp_shadow' ? 'Expectancy R' : 'Balanced acc.'} <strong>{formatNumber(item.artifact_type === 'scalp_shadow' ? expectancy : balancedAccuracy, 3)}</strong></span>
                          <span>Evidence <strong>{evidence}</strong></span>
                          <span>Dataset <strong translate="no">{item.dataset_fingerprint ? `${item.dataset_fingerprint.slice(0, 8)}…` : 'legacy'}</strong></span>
                        </div>
                        <small>{item.reviewed_at ? `Reviewed ${formatEventTime(item.reviewed_at)}` : `Registered ${formatEventTime(item.created_at)}`}{item.review_reason ? ` · ${item.review_reason}` : ''}</small>
                        <div className="button-row registry-actions" role="group" aria-label={`Review actions for ${fileName}`}>
                          {showPromote && <button type="button" disabled={!canPromote || reviewBusy} onClick={() => startRegistryReview(item, 'promote-shadow-champion')}>Promote shadow</button>}
                          {canReset && <button type="button" disabled={reviewBusy} onClick={() => startRegistryReview(item, 'reset-to-challenger')}>Reset</button>}
                          {canReject && <button type="button" className="danger" disabled={reviewBusy} onClick={() => startRegistryReview(item, 'reject')}>Reject</button>}
                          {canRetire && <button type="button" disabled={reviewBusy} onClick={() => startRegistryReview(item, 'retire')}>Retire</button>}
                        </div>
                        {showPromote && !canPromote && <small className="registry-requirement">Promotion requires positive validation-edge evidence.</small>}
                        {reviewOpen && (
                          <form className="registry-review-form" onSubmit={submitRegistryReview}>
                            <label htmlFor={`registry-review-reason-${item.id}`}>Reason for {MODEL_REVIEW_ACTIONS[registryReview.action]?.toLowerCase() || 'review'}</label>
                            <textarea
                              id={`registry-review-reason-${item.id}`}
                              rows="3"
                              maxLength="500"
                              value={registryReviewReason}
                              onChange={(event) => setRegistryReviewReason(event.target.value)}
                              aria-describedby={`registry-review-help-${item.id}`}
                              placeholder="Optional audit reason"
                            />
                            <p className="muted-text" id={`registry-review-help-${item.id}`}>
                              {registryReview.action === 'promote-shadow-champion'
                                ? 'This selects the reference artifact for future shadow comparison only. It does not activate live trading, resize positions, or bypass deterministic controls.'
                                : 'This changes research governance status only. Live execution remains controlled by the EA and risk layer.'}
                            </p>
                            <div className="button-row">
                              <button type="submit" className={registryReview.action === 'reject' ? 'danger' : 'primary'} disabled={reviewBusy}>{reviewBusy ? 'Recording…' : `Confirm ${MODEL_REVIEW_ACTIONS[registryReview.action] || 'review'}`}</button>
                              <button type="button" disabled={reviewBusy} onClick={cancelRegistryReview}>Cancel</button>
                            </div>
                          </form>
                        )}
                      </article>
                    )
                  })}
                </div>
              ) : <EmptyState title="No governed artifacts yet">Training artifacts will be registered here after the next completed run.</EmptyState>}
              <p className="muted-text">{trainingRegistryItems[0]?.governance_boundary || 'Model status is research governance only. Missing artifacts or features must fail safely, and deterministic risk controls remain authoritative.'}</p>
            </section>

            <section className="panel training-outcome-learning" aria-label="Continuous outcome learning readiness">
              <div className="panel-header">
                <div>
                  <h2>Continuous Outcome Learning</h2>
                  <p>Completed realized, shadow, and AI-context outcomes are measured for controlled batch review. Nothing here trains or activates a model automatically.</p>
                </div>
                <Pill tone={outcomeReadiness.continuous_outcome_learning_ready ? 'good' : 'muted'}>{outcomeReadiness.continuous_outcome_learning_ready ? 'evidence gates passed' : 'collecting evidence'}</Pill>
              </div>
              {outcomeLearning ? (
                <>
                  <div className="stats-grid compact-stats" role="group" aria-label="Continuous outcome evidence summary">
                    <Card title="Realized Outcomes" value={formatNumber(outcomeComposition.realized_round_trips_included, 0)} detail={`${formatNumber(outcomeComposition.open_or_pending_excluded_total, 0)} incomplete/pending excluded`} tone="neutral" />
                    <Card title="Shadow Outcomes" value={formatNumber(outcomeComposition.shadow_outcomes_included, 0)} detail={`${formatNumber(outcomeLearning.shadow?.directional_policy_completed, 0)} selected · ${formatNumber(outcomeLearning.shadow?.outcome_rows_included, 0)} side labels`} tone="neutral" />
                    <Card title="Shadow Expectancy" value={outcomeShadowMetrics.expectancy !== null && outcomeShadowMetrics.expectancy !== undefined ? `${formatNumber(outcomeShadowMetrics.expectancy, 3)} R` : '—'} detail={outcomeShadowInterval.available ? `95% interval ${formatNumber(outcomeShadowInterval.low_95, 3)}R to ${formatNumber(outcomeShadowInterval.high_95, 3)}R` : 'uncertainty interval unavailable'} tone={signedTone(outcomeShadowMetrics.expectancy)} />
                    <Card title="Shadow Tail Risk" value={outcomeShadowMetrics.tail_loss_p05 !== null && outcomeShadowMetrics.tail_loss_p05 !== undefined ? `${formatNumber(outcomeShadowMetrics.tail_loss_p05, 2)} R` : '—'} detail={`max drawdown ${formatNumber(outcomeShadowMetrics.max_drawdown, 2)}R · streak ${outcomeShadowMetrics.max_losing_streak || 0}`} tone={signedTone(outcomeShadowMetrics.tail_loss_p05)} />
                    <Card title="Calibration Error" value={outcomeLearning.shadow?.calibration?.calibration_error !== null && outcomeLearning.shadow?.calibration?.calibration_error !== undefined ? formatPercent((outcomeLearning.shadow.calibration.calibration_error || 0) * 100) : '—'} detail={`Brier ${formatNumber(outcomeLearning.shadow?.calibration?.brier_score, 4)}`} tone="neutral" />
                    <Card title="Spread Evidence" value={spreadCoveragePct !== null ? formatPercent(spreadCoveragePct) : '—'} detail={primarySpreadSeries ? `${primarySpreadSeries.symbol} ${primarySpreadSeries.timeframe}: p75 ${formatNumber(primarySpreadSeries.recommended_fallback_spread_price, 5)} · stress ${formatNumber(primarySpreadSeries.stress_spread_price, 5)}` : 'no broker spread series yet'} tone={spreadCoveragePct !== null && spreadCoveragePct >= 80 ? 'good' : 'warn'} />
                    <Card title="Realized Expectancy" value={formatSignedAccountMoney(outcomeRealizedMetrics.expectancy)} detail={outcomeRealizedInterval.available ? `95% interval ${formatSignedAccountMoney(outcomeRealizedInterval.low_95)} to ${formatSignedAccountMoney(outcomeRealizedInterval.high_95)}` : 'uncertainty interval unavailable'} tone={signedTone(outcomeRealizedMetrics.expectancy)} />
                  </div>

                  <div className="metric-strip" role="group" aria-label="Outcome learning dataset composition">
                    <span>AI-context outcomes <strong>{formatNumber(outcomeComposition.ai_context_outcomes_included, 0)}</strong></span>
                    <span>Counterfactual side labels <strong>{formatNumber(outcomeLearning.shadow?.counterfactual_rows_included, 0)}</strong></span>
                    <span>Labeled abstentions <strong>{formatNumber(outcomeLearning.shadow?.abstention_episodes_labeled, 0)}</strong></span>
                    <span>Non-overlapping shadow episodes <strong>{formatNumber(outcomeOverlap.non_overlapping_episodes, 0)}</strong></span>
                    <span>Max concurrent episodes <strong>{formatNumber(outcomeOverlap.max_concurrent_episodes, 0)}</strong></span>
                    <span>Completed evidence <strong>{formatNumber(outcomeComposition.completed_total, 0)}</strong></span>
                    <span>Baseline challenger <strong>{outcomeReadiness.baseline_challenger_ready ? 'manual training data ready' : `waiting · ${outcomeBaselineGates.filter((gate) => gate.passed).length}/${outcomeBaselineGates.length} gates`}</strong></span>
                    <span>Snapshot <strong translate="no">{outcomeSnapshot.latest_fingerprint ? `${outcomeSnapshot.latest_fingerprint.slice(0, 8)}…` : 'none'}</strong></span>
                    <span>New since snapshot <strong>{formatNumber(outcomeSnapshot.new_completed_since_snapshot, 0)}</strong></span>
                  </div>

                  <h3>Evidence Gates</h3>
                  <div className="decision-list compact-list outcome-gate-list">
                    {outcomeEvidenceGates.map((gate) => (
                      <article key={gate.key}>
                        <div className="record-heading">
                          <strong>{gate.label}</strong>
                          <Pill tone={gate.passed ? 'good' : 'warn'}>{gate.passed ? 'passed' : 'waiting'}</Pill>
                        </div>
                        <small>Current {formatOutcomeGateCurrent(gate.key, gate.current)} · required {formatOutcomeGateRequired(gate.key, gate.required)}</small>
                        <p>{gate.detail}</p>
                      </article>
                    ))}
                  </div>

                  <h3>Next Controlled Actions</h3>
                  <ul className="check-list">
                    {outcomeActions.slice(0, 4).map((action) => <li key={action}>{action}</li>)}
                  </ul>
                  <p className="muted-text">{outcomeLearning.knowledge_boundary}</p>
                  {outcomeLearning.shadow?.dependence_note ? <p className="muted-text">{outcomeLearning.shadow.dependence_note}</p> : null}
                  {spreadQuality?.limitations?.[0] ? <p className="muted-text">{spreadQuality.limitations[0]}</p> : null}
                  <p className="muted-text">Small-sample intervals are uncertainty warnings, not proof of edge. Challenger training remains manual batch work, and production activation is outside this workflow.</p>
                </>
              ) : (
                <EmptyState title="Outcome evidence unavailable">The backend continuous-learning report has not loaded yet.</EmptyState>
              )}
            </section>

            <section className="panel training-jobs">
              <div className="panel-header">
                <div>
                  <h2>Training Jobs</h2>
                  <p>Ingestion and model jobs started during this backend session.</p>
                </div>
                <Pill>{trainingJobs.length}</Pill>
              </div>
              <div className="decision-list">
                {trainingJobs.map((job) => (
                  <article key={job.id}>
                    <div className="record-heading"><strong>{job.kind}</strong><Pill tone={job.status === 'completed' ? 'good' : job.status === 'failed' ? 'bad' : 'warn'}>{job.status}</Pill></div>
                    <small>{formatEventTime(job.created_at)}</small>
                    <p>{job.error || (job.result?.totals ? `Inserted ${job.result.totals.market_bars} bars, ${job.result.totals.macro_observations} macro observations, ${job.result.totals.economic_events} events.` : 'Job accepted.')}</p>
                  </article>
                ))}
                {!trainingJobs.length && <EmptyState title="No training jobs">Data ingestion and model training jobs will appear here.</EmptyState>}
              </div>
            </section>

            <form className="panel form training-ingest" onSubmit={ingestTrainingData}>
              <div className="panel-header">
                <div>
                  <h2>Ingest Public Data</h2>
                  <p>Build local datasets without paid market-data keys.</p>
                </div>
                <Pill tone="good">Free sources</Pill>
              </div>
              <div className="form-row">
                <Field label="Symbol"><input required name="training-symbol" autoComplete="off" spellCheck={false} value={trainingForm.symbol} onChange={(e) => setTrainingForm({ ...trainingForm, symbol: e.target.value })} /></Field>
                <Field label="Timeframe"><select name="training-timeframe" autoComplete="off" value={trainingForm.timeframe} onChange={(e) => setTrainingForm({ ...trainingForm, timeframe: e.target.value })}>{RESEARCH_TIMEFRAMES.map((tf) => <option key={tf}>{tf}</option>)}</select></Field>
              </div>
              <Field label="Market Sources" hint="Comma-separated: mt5,yahoo,biquote,dukascopy,stooq. Prefer mt5 after exporting broker bars; Yahoo maps XAUUSD to GC=F futures."><input name="market-sources" autoComplete="off" spellCheck={false} value={trainingForm.market_sources} onChange={(e) => setTrainingForm({ ...trainingForm, market_sources: e.target.value })} /></Field>
              <label className="checkbox"><input type="checkbox" checked={trainingForm.include_macro} onChange={(e) => setTrainingForm({ ...trainingForm, include_macro: e.target.checked })} /> <span>Include FRED, ECB, BLS, SPDR holdings, and CFTC positioning data</span></label>
              <label className="checkbox"><input type="checkbox" checked={trainingForm.include_calendar} onChange={(e) => setTrainingForm({ ...trainingForm, include_calendar: e.target.checked })} /> <span>Include public economic calendar data</span></label>
              <button type="submit" className="primary" disabled={busy === 'ingest-training'}>{busy === 'ingest-training' ? 'Starting…' : 'Start Data Ingestion'}</button>
              <details className="training-details">
                <summary>Broker-specific export instructions</summary>
                <p className="muted-text">Compile <span translate="no">MoneyMoreExportBars.mq5</span>, close MT5, run <span translate="no">python tools/run_mt5_bar_export.py</span>, then include <strong>mt5</strong> in Market Sources. Use <span translate="no">--server-tz eu-dst</span> or <span translate="no">fixed</span> if the broker does not use the default GMT+2/US-DST model. This uses exact broker bars rather than Yahoo/proxy prices.</p>
              </details>
            </form>

            <form className="panel form training-model" onSubmit={startTrainingRun}>
              <div className="panel-header">
                <div>
                  <h2>Train Research Model</h2>
                  <p>Leakage-aware directional classifier with walk-forward validation.</p>
                </div>
                <Pill tone="warn">Research only</Pill>
              </div>
              <div className="form-row">
                <Field label="Training Source"><select name="training-source" autoComplete="off" value={trainingForm.source} onChange={(e) => setTrainingForm({ ...trainingForm, source: e.target.value })}>{['user', 'mt5', 'yahoo', 'biquote', 'dukascopy', 'stooq'].map((source) => <option key={source}>{source}</option>)}</select></Field>
                <Field label="Horizon Bars"><input name="horizon-bars" type="number" min="4" max="256" inputMode="numeric" autoComplete="off" value={trainingForm.horizon_bars} onChange={(e) => setTrainingForm({ ...trainingForm, horizon_bars: e.target.value })} /></Field>
              </div>
              <Field label="Minimum Rows"><input name="minimum-rows" type="number" min="240" max="100000" inputMode="numeric" autoComplete="off" value={trainingForm.min_rows} onChange={(e) => setTrainingForm({ ...trainingForm, min_rows: e.target.value })} /></Field>
              <button type="submit" className="primary" disabled={busy === 'train-model'}>{busy === 'train-model' ? 'Starting…' : 'Start Training Job'}</button>
              <button type="button" onClick={runTrainingPrediction} disabled={busy === 'predict-model' || !trainingRuns.some((run) => run.status === 'completed')}>{busy === 'predict-model' ? 'Inferring…' : 'Run Latest Inference'}</button>
              {trainingPrediction && (
                <dl className="kv">
                  <div><dt>Direction</dt><dd>{trainingPrediction.direction}</dd></div>
                  <div><dt>Probability up</dt><dd>{formatPercent((trainingPrediction.probability_up ?? 0) * 100)}</dd></div>
                  <div><dt>Suggested bias</dt><dd>{trainingPrediction.suggested_ai_bias}</dd></div>
                  <div><dt>Data bar</dt><dd translate="no">{trainingPrediction.bar_timestamp?.slice(0, 16)}</dd></div>
                </dl>
              )}
              <p className="muted-text">Default horizon 16 means the model predicts the direction approximately four hours ahead on M15. Validation uses time-ordered folds with a matching purge gap.</p>
            </form>

            <section className="panel training-scalp">
              <div className="panel-header">
                <div>
                  <h2>Scalp Shadow Mode</h2>
                  <p>Cost-aware scalp model output recorded for observation only — never executable instructions.</p>
                </div>
                <Pill tone={scalpShadow?.latest?.validation_edge ? 'warn' : 'muted'}>{scalpShadow?.latest ? 'shadow only' : 'no model'}</Pill>
              </div>
              <div className="scalp-layout">
                <div className="scalp-output">
                  {scalpShadow?.latest ? (
                    <>
                      <dl className="kv">
                        <div><dt>Shadow bias</dt><dd>{scalpShadow.latest.shadow_bias}</dd></div>
                        <div><dt>Raw model signal</dt><dd>{scalpShadow.latest.raw_model_signal || scalpShadow.latest.raw_signal}</dd></div>
                        <div><dt>Long / short probability</dt><dd>{formatPercent((scalpShadow.latest.probability_long ?? 0) * 100)} / {formatPercent((scalpShadow.latest.probability_short ?? 0) * 100)}</dd></div>
                        <div><dt>Risk multiplier</dt><dd>0.00 — observation only</dd></div>
                        <div><dt>Data bar</dt><dd translate="no">{formatEventTime(scalpShadow.latest.bar_timestamp)}</dd></div>
                        <div><dt>Validation edge</dt><dd>{scalpShadow.latest.validation_edge ? 'passed strict research screen' : 'not proven'}</dd></div>
                      </dl>
                      <p className="muted-text">Even when the validation screen passes, this remains shadow mode. Activation requires explicit owner approval after broker-data validation and successful shadow/demo evidence.</p>
                      {scalpShadow?.scorecard?.length ? (
                        <div className="table-wrap">
                          <table>
                            <thead>
                              <tr><th scope="col">Signal</th><th scope="col">Predictions</th><th scope="col">Evaluated</th><th scope="col">Avg R</th><th scope="col">Total R</th><th scope="col">Wins</th><th scope="col">Losses</th></tr>
                            </thead>
                            <tbody>
                              {scalpShadow.scorecard.map((row) => (
                                <tr key={`${row.model_path}-${row.raw_signal}`}>
                                  <td data-label="Signal">{row.raw_signal}</td>
                                  <td data-label="Predictions" translate="no">{row.predictions}</td>
                                  <td data-label="Evaluated" translate="no">{row.evaluated || 0}</td>
                                  <td data-label="Avg R" translate="no">{row.avg_net_r == null ? '—' : formatNumber(row.avg_net_r, 3)}</td>
                                  <td data-label="Total R" translate="no">{row.total_net_r == null ? '—' : formatNumber(row.total_net_r, 2)}</td>
                                  <td data-label="Wins" translate="no">{row.wins || 0}</td>
                                  <td data-label="Losses" translate="no">{row.losses || 0}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ) : <p className="muted-text">No scored shadow outcomes yet. Signals are scored after their full barrier horizon has closed.</p>}
                    </>
                  ) : <EmptyState title="No scalp shadow artifact">Run a scalp training job; completed runs now save a shadow-only model artifact. Refresh inference after training finishes.</EmptyState>}
                </div>
                <div className="scalp-controls" aria-label="Scalp training cost and validation controls">
                  <div className="scalp-control-grid">
                    <Field label="Stop ATR ×"><input type="number" step="0.1" min="0.1" max="5" value={scalpTrainForm.stop_atr_mult} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, stop_atr_mult: e.target.value })} /></Field>
                    <Field label="Target ATR ×"><input type="number" step="0.1" min="0.1" max="5" value={scalpTrainForm.target_atr_mult} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, target_atr_mult: e.target.value })} /></Field>
                    <Field label="Max bars"><input type="number" step="1" min="1" max="200" value={scalpTrainForm.max_bars} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, max_bars: e.target.value })} /></Field>
                    <Field label="Spread cost"><input type="number" step="0.01" min="0" value={scalpTrainForm.spread} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, spread: e.target.value })} /></Field>
                    <Field label="Slippage / side"><input type="number" step="0.01" min="0" value={scalpTrainForm.slippage_price} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, slippage_price: e.target.value })} /></Field>
                    <Field label="Spread stress" hint="Audit high percentile in price units; XAUUSD p95 examples were 0.17-0.46."><input type="number" step="0.01" min="0" value={scalpTrainForm.spread_stress} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, spread_stress: e.target.value })} /></Field>
                    <Field label="Holdout bars" hint="Reserved final bars for a frozen-model holdout; use 0 only for exploratory scans."><input type="number" step="500" min="0" max="50000" value={scalpTrainForm.holdout_bars} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, holdout_bars: e.target.value })} /></Field>
                    <Field label="Commission / lot round trip" hint="Use observed broker commission only. If unknown, keep a conservative nonzero estimate and treat the result as unproven."><input type="number" step="0.5" min="0" value={scalpTrainForm.commission_per_lot} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, commission_per_lot: e.target.value })} /></Field>
                  </div>
                  <label className="ack-row training-contract-row">
                    <input type="checkbox" checked={Boolean(scalpTrainForm.use_bot_execution_config)} onChange={(e) => setScalpTrainForm({ ...scalpTrainForm, use_bot_execution_config: e.target.checked })} />
                    <span>Use the matching bot's exact execution contract: effective ATR stop/target, timeframe, mode, spread gate, hold cap, and current control-file lineage. Required for artifacts intended to gate autonomous entries.</span>
                  </label>
                  <div className="button-row">
                    <button type="button" className="primary" onClick={startScalpTraining} disabled={busy === 'scalp-train'}>{busy === 'scalp-train' ? 'Starting…' : 'Start Scalp Training'}</button>
                    <button type="button" onClick={refreshScalpShadow} disabled={busy === 'scalp-shadow'}>{busy === 'scalp-shadow' ? 'Recording…' : 'Refresh Shadow Inference'}</button>
                  </div>
                </div>
              </div>
            </section>

            <section className="panel training-boundary">
              <div className="panel-header">
                <div>
                  <h2>Source Boundary</h2>
                  <p>What public data can and cannot teach the execution engine.</p>
                </div>
                <Pill tone="warn">Important</Pill>
              </div>
              <ul className="check-list">
                <li>Yahoo XAUUSD training uses GC=F futures as a proxy, not broker spot quotes.</li>
                <li>FRED, ECB, BLS, SPDR holdings, CFTC positioning, and calendar data describe macro regime, institutional demand, and event risk; they do not predict entries alone.</li>
                <li>SEC 13F holdings are quarterly and equity-centric, so they are deferred for this intraday gold model.</li>
                <li>Production use still requires broker-specific export, realistic-cost backtests, out-of-sample validation, and demo forward testing.</li>
              </ul>
            </section>
          </section>
        )}

        {tab === 'revenue' && (
          <section className="page-grid" aria-label="Revenue analytics">
            <div className="stats-grid">
              <Card title="Current Equity" value={formatAccountMoney(revenueSummary.current_equity)} detail={revenueAvailable ? `Balance ${formatAccountMoney(revenueSummary.current_balance)} · account currency` : 'No terminal snapshot available'} tone={revenueAvailable ? 'good' : 'neutral'} />
              <Card title="Floating P&L" value={formatSignedAccountMoney(floatingProfit)} detail={revenueAvailable ? formatPositionsDetail(revenueSummary.positions) : 'Open-position valuation unavailable'} tone={signedTone(floatingProfit)} />
              <Card title="Observed Change" value={formatSignedAccountMoney(observedChange)} detail={revenueSeries.length ? `${formatPercent(revenueSummary.observed_change_percent, true)} since first snapshot` : 'No observation window yet'} tone={signedTone(observedChange)} />
              <Card title="Max Drawdown" value={formatAccountMoney(maxDrawdown)} detail={revenueSeries.length ? `${formatPercent(revenueSummary.max_drawdown_percent)} below observed peak` : 'No equity observations yet'} tone={maxDrawdown > 0 ? 'warn' : 'neutral'} />
            </div>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Observed Equity Curve</h2>
                  <p>Periodic terminal snapshots stored locally by the control plane.</p>
                </div>
                <Pill tone={revenueSeries.length ? 'good' : 'muted'}>{revenueSeries.length} snapshots</Pill>
              </div>
              {revenueSeries.length > 1 ? (
                <EquityChart series={revenueSeries} />
              ) : (
                <EmptyState title={revenueAvailable ? 'Collecting baseline snapshots' : 'Waiting for EA telemetry'}>
                  {revenueAnalytics
                    ? 'The backend records equity snapshots while the expert advisor heartbeat is available. At least two snapshots are required before the curve can be drawn.'
                    : 'The revenue analytics endpoint is unavailable. Restart the backend so it can load the analytics collector and begin storing equity snapshots.'}
                </EmptyState>
              )}
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Measurement Scope</h2>
                  <p>What these numbers do—and do not—represent.</p>
                </div>
                <Pill tone="warn">Important</Pill>
              </div>
              <ul className="check-list">
                <li>Equity movement includes open-position floating profit and loss.</li>
                <li>Observed change is measured only since the first locally stored snapshot; it is not lifetime account performance.</li>
                <li>Closed-trade revenue attribution is not available yet because terminal trade history is not ingested.</li>
                <li>Values remain in the account currency reported by the terminal; no currency conversion is applied.</li>
              </ul>
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Collection Status</h2>
                  <p>Telemetry coverage behind the analytics view.</p>
                </div>
                <Pill tone={revenueAvailable ? 'good' : 'muted'}>{revenueAvailable ? 'Collecting' : 'Waiting'}</Pill>
              </div>
              <dl className="kv">
                <div><dt>Telemetry bridge</dt><dd>{revenueAvailable ? 'Reporting' : 'No heartbeat'}</dd></div>
                <div><dt>Stored snapshots</dt><dd>{revenueSummary.snapshots ?? 0}</dd></div>
                <div><dt>Terminal account</dt><dd translate="no">{revenueSummary.account ?? 'Unknown'}</dd></div>
                <div><dt>Observation window</dt><dd translate="no">{revenueSummary.first_timestamp ? `${revenueSummary.first_timestamp} → ${revenueSummary.latest_timestamp}` : 'Not started'}</dd></div>
              </dl>
            </section>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Recent Snapshots</h2>
                  <p>Accessible tabular record backing the equity curve.</p>
                </div>
                <Pill>{recentRevenueSnapshots.length}</Pill>
              </div>
              {recentRevenueSnapshots.length ? (
                <div className="table-wrap">
                  <table>
                    <caption>Most recent equity snapshots, shown in terminal server time</caption>
                    <thead>
                      <tr><th scope="col">Time</th><th scope="col">Account</th><th scope="col">Equity</th><th scope="col">Balance</th><th scope="col">Floating P&L</th><th scope="col">Positions</th></tr>
                    </thead>
                    <tbody>
                      {recentRevenueSnapshots.map((point) => (
                        <tr key={point.id ?? `${point.account}-${point.timestamp}`}>
                          <td data-label="Time"><strong translate="no">{point.timestamp}</strong></td>
                          <td data-label="Account" translate="no">{point.account}</td>
                          <td data-label="Equity">{formatAccountMoney(point.equity)}</td>
                          <td data-label="Balance">{formatAccountMoney(point.balance)}</td>
                          <td data-label="Floating P&L">{formatSignedAccountMoney(point.floating_profit)}</td>
                          <td data-label="Positions">{point.positions ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <EmptyState title="No snapshots stored">Attach the expert advisor and keep the backend running to begin building local performance history.</EmptyState>}
            </section>
          </section>
        )}

        {tab === 'trading' && <TradingPage accounts={accounts} />}

        {tab === 'charts' && <ChartsPage />}

        {tab === 'trades' && (
          <section className="page-grid" aria-label="Trades report">
            {!tradesLive?.available ? (
              <section className="panel wide">
                <div className="panel-header">
                  <div>
                    <h2>Trade Results</h2>
                    <p>Trades taken and their money results.</p>
                  </div>
                  <Pill tone="muted">Waiting</Pill>
                </div>
                <EmptyState title="No trade data reported yet">
                  {tradesLive?.message || 'Start MetaTrader 5 with the MoneyMoreAutonomousEA attached to a chart. The account trade report will appear here within seconds.'}
                </EmptyState>
              </section>
            ) : (
              <>
                <div className="stats-grid" role="group" aria-label="Money summary">
                  <Card title="Net Profit" value={formatSignedAccountMoney(tradesLive.analytics?.net_profit)} detail={`${closedTradeCount} closed · ${winningTradeCount} ${winnerLabel} · ${losingTradeCount} ${loserLabel}`} tone={signedTone(tradesLive.analytics?.net_profit)} />
                  <Card title="Money Won" value={formatSignedAccountMoney(tradesLive.analytics?.gross_profit)} detail={winningTradesLabel} tone={signedTone(tradesLive.analytics?.gross_profit)} />
                  <Card title="Money Lost" value={formatSignedAccountMoney(tradesLive.analytics?.gross_loss)} detail={losingTradesLabel} tone={signedTone(tradesLive.analytics?.gross_loss)} />
                  <Card title="Cost Impact" value={formatSignedAccountMoney(tradeCostImpact)} detail={`commission ${formatSignedAccountMoney(totalTradeCommission)} · swap ${formatSignedAccountMoney(totalTradeSwap)}`} tone={signedTone(tradeCostImpact)} />
                </div>

                <section className="panel wide" aria-label="End-of-day trade learning">
                  <div className="panel-header">
                    <div>
                      <h2>End-of-Day Learning</h2>
                      <p>Persistent net-profit evidence from real closed round trips, grouped by terminal server day. Recommendations are observational and never self-apply.</p>
                    </div>
                    <Pill tone={tradeLearning?.available ? 'good' : 'muted'}>{tradeLearning?.available ? `${learningOverall.trades || 0} preserved` : 'waiting'}</Pill>
                  </div>
                  {!tradeLearning?.available ? (
                    <EmptyState title="No learning memory yet">{tradeLearning?.message || 'Closed MT5 round trips will be preserved here after trades close.'}</EmptyState>
                  ) : (
                    <>
                      <div className="stats-grid compact-stats" role="group" aria-label="Learning summary">
                        <Card title="Latest Day Net" value={formatSignedAccountMoney(latestLearningDay?.net_profit)} detail={latestLearningDay ? `${latestLearningDay.day} · ${latestLearningDay.trades} trades` : 'no completed day'} tone={signedTone(latestLearningDay?.net_profit)} />
                        <Card title="Expectancy / Trade" value={formatSignedAccountMoney(learningOverall.expectancy)} detail={`${learningOverall.trades || 0} closed round trips`} tone={signedTone(learningOverall.expectancy)} />
                        <Card title="Payoff Ratio" value={formatNumber(learningOverall.payoff_ratio, 2)} detail={`avg win ${formatSignedAccountMoney(learningOverall.average_win)} · avg loss ${formatSignedAccountMoney(learningOverall.average_loss)}`} tone={(learningOverall.payoff_ratio || 0) >= 1 ? 'good' : 'warn'} />
                        <Card title="Cost Drag" value={learningOverall.cost_share_of_gross_profit !== null && learningOverall.cost_share_of_gross_profit !== undefined ? formatPercent(learningOverall.cost_share_of_gross_profit * 100) : '—'} detail={`${formatSignedAccountMoney(learningOverall.cost_amount)} measured costs`} tone={(learningOverall.cost_share_of_gross_profit || 0) > 0.15 ? 'warn' : 'neutral'} />
                      </div>
                      <div className="metric-strip" role="group" aria-label="Learning risk evidence">
                        <span>Worst-loss share <strong>{learningOverall.worst_loss_share_of_gross_profit !== null && learningOverall.worst_loss_share_of_gross_profit !== undefined ? formatPercent(learningOverall.worst_loss_share_of_gross_profit * 100) : '—'}</strong></span>
                        <span>Max losing streak <strong>{learningOverall.max_losing_streak || 0}</strong></span>
                        <span>Profit factor <strong>{formatNumber(learningOverall.profit_factor, 2)}</strong></span>
                        <span>Setup attribution <strong>{tradeLearning.coverage?.setup_coverage !== null && tradeLearning.coverage?.setup_coverage !== undefined ? formatPercent((tradeLearning.coverage?.setup_coverage || 0) * 100) : '—'}</strong></span>
                        <span>Exit-reason attribution <strong>{tradeLearning.coverage?.exit_reason_coverage !== null && tradeLearning.coverage?.exit_reason_coverage !== undefined ? formatPercent((tradeLearning.coverage?.exit_reason_coverage || 0) * 100) : '—'}</strong></span>
                        <span>Market-context join <strong>{tradeLearning.coverage?.market_context_coverage !== null && tradeLearning.coverage?.market_context_coverage !== undefined ? formatPercent((tradeLearning.coverage?.market_context_coverage || 0) * 100) : '—'}</strong></span>
                        <span>MFE/MAE coverage <strong>{tradeLearning.coverage?.excursion_coverage !== null && tradeLearning.coverage?.excursion_coverage !== undefined ? formatPercent((tradeLearning.coverage?.excursion_coverage || 0) * 100) : '—'}</strong></span>
                        <span>Shadow-prediction links <strong>{tradeLearning.coverage?.shadow_link_coverage !== null && tradeLearning.coverage?.shadow_link_coverage !== undefined ? formatPercent((tradeLearning.coverage?.shadow_link_coverage || 0) * 100) : '—'}</strong></span>
                        <span>AI-control links <strong>{tradeLearning.coverage?.ai_control_link_coverage !== null && tradeLearning.coverage?.ai_control_link_coverage !== undefined ? formatPercent((tradeLearning.coverage?.ai_control_link_coverage || 0) * 100) : '—'}</strong></span>
                      </div>
                      {Object.keys(learningOutcomeCategories).length ? (
                        <div className="metric-strip" role="group" aria-label="Bounded outcome attribution counts">
                          {Object.entries(learningOutcomeCategories).slice(0, 6).map(([category, count]) => (
                            <span key={category}>{category.replace(/-/g, ' ')} <strong>{count}</strong></span>
                          ))}
                        </div>
                      ) : null}
                      <p className="muted-text">Outcome categories are bounded evidence labels, not final causal proof. They separate execution-cost erasure, likely trade-management loss, and unsupported directional movement where MFE/MAE evidence is available.</p>

                      <h3>Learning Signals</h3>
                      <div className="decision-list compact-list">
                        {learningRecommendations.slice(0, 6).map((item) => (
                          <article key={`${item.category}-${item.title}`}>
                            <div className="record-heading">
                              <strong>{item.title}</strong>
                              <Pill tone={item.severity === 'critical' ? 'bad' : item.severity === 'warning' ? 'warn' : 'neutral'}>{item.category}</Pill>
                            </div>
                            <small>{item.evidence}</small>
                            <p>{item.recommendation}</p>
                          </article>
                        ))}
                        {!learningRecommendations.length && <EmptyState title="No learning signal yet">More closed trades are required before amplification or correction candidates can be trusted.</EmptyState>}
                      </div>

                      {topLearningSegments.length ? (
                        <>
                          <h3>Strongest Evidence Slices</h3>
                          <div className="table-wrap">
                            <table>
                              <thead>
                                <tr><th scope="col">Slice</th><th scope="col">Trades</th><th scope="col">Net</th><th scope="col">Expectancy</th><th scope="col">PF</th><th scope="col">Payoff</th></tr>
                              </thead>
                              <tbody>
                                {topLearningSegments.map((segment) => (
                                  <tr key={`${segment.dimension}-${segment.key}`}>
                                    <td><strong>{segment.dimension}</strong><small>{segment.key}</small></td>
                                    <td>{segment.trades}</td>
                                    <td className={segment.net_profit >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(segment.net_profit)}</td>
                                    <td className={segment.expectancy >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(segment.expectancy)}</td>
                                    <td>{formatNumber(segment.profit_factor, 2)}</td>
                                    <td>{formatNumber(segment.payoff_ratio, 2)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </>
                      ) : null}

                      {learningDailyReviews.length ? (
                        <>
                          <h3>Recent Server-Day Reviews</h3>
                          <div className="table-wrap">
                            <table>
                              <thead>
                                <tr><th scope="col">Day</th><th scope="col">Trades</th><th scope="col">Net</th><th scope="col">Expectancy</th><th scope="col">Worst Loss</th><th scope="col">Cost Drag</th></tr>
                              </thead>
                              <tbody>
                                {learningDailyReviews.slice(0, 7).map((day) => (
                                  <tr key={`${day.account}-${day.magic}-${day.day}`}>
                                    <td><strong translate="no">{day.day}</strong></td>
                                    <td>{day.trades} · {day.wins}W/{day.losses}L</td>
                                    <td className={day.net_profit >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(day.net_profit)}</td>
                                    <td>{formatSignedAccountMoney(day.expectancy)}</td>
                                    <td className="profit-negative">{formatSignedAccountMoney(day.worst_loss)}</td>
                                    <td>{day.cost_share_of_gross_profit !== null && day.cost_share_of_gross_profit !== undefined ? formatPercent(day.cost_share_of_gross_profit * 100) : '—'}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </>
                      ) : null}
                      <p className="muted-text">Times are terminal server times. These signals cannot raise risk, disable protections, or rewrite control files automatically; amplification requires out-of-sample/demo validation and explicit approval.</p>
                    </>
                  )}
                </section>

                <section className="panel wide">
                  <div className="panel-header">
                    <div>
                      <h2>Trade Results</h2>
                      <p>Round-trip trades reported by the expert advisor, most recent first. Open results are live floating profit when available.</p>
                    </div>
                    <Pill tone={tradesLive.fresh ? 'good' : 'warn'}>{tradesLive.fresh ? 'Live report' : 'Stale report'}</Pill>
                  </div>
                  {tradeRows.length ? (
                    <div className="table-wrap deals-scroll" tabIndex={0} role="region" aria-label="Trade results table">
                      <table>
                        <caption>Trades taken, their costs, and their profit or loss in account currency</caption>
                        <thead>
                          <tr><th scope="col">Trade</th><th scope="col">Direction</th><th scope="col">Volume</th><th scope="col">Opened</th><th scope="col">Closed</th><th scope="col">Costs</th><th scope="col">Result</th></tr>
                        </thead>
                        <tbody>
                          {tradeRows.map((trade) => {
                            const result = numericValue(trade.result)
                            const cost = numericValue(trade.cost) ?? 0
                            return (
                              <tr key={trade.position_id}>
                                <td data-label="Trade"><strong translate="no">{trade.symbol}</strong><small translate="no">#{trade.position_id}</small></td>
                                <td data-label="Direction"><Pill tone={trade.direction === 'buy' ? 'good' : 'bad'}>{trade.direction}</Pill></td>
                                <td data-label="Volume">{trade.volume}</td>
                                <td data-label="Opened"><strong translate="no">{trade.open_time}</strong><small translate="no">@ {trade.open_price ?? '—'}</small></td>
                                <td data-label="Closed">{trade.closed ? <><strong translate="no">{trade.close_time}</strong><small translate="no">@ {trade.close_price ?? '—'}</small></> : <Pill tone="muted">Open</Pill>}</td>
                                <td data-label="Costs" className={cost < 0 ? 'profit-negative' : cost > 0 ? 'profit-positive' : undefined}>{formatSignedAccountMoney(cost)}</td>
                                <td data-label="Result" className={result === null ? undefined : result >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(result)}</td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : <EmptyState title="No trades reported">Trades will appear here after the account has opened or closed positions in the reported history.</EmptyState>}
                </section>
              </>
            )}

            <section className="panel wide" aria-label="Execution quality telemetry">
              <div className="panel-header">
                <div>
                  <h2>Execution Quality</h2>
                  <p>Intended versus actual entry prices, spread at submission, rejections, and linked server transactions.</p>
                </div>
                <Pill tone={executionQuality?.available ? 'good' : 'muted'}>{executionQuality?.available ? `${executionSummary.attempts || 0} attempts` : 'waiting'}</Pill>
              </div>
              {!executionQuality?.available ? (
                <EmptyState title="No execution telemetry yet">{executionQuality?.message || 'Attach the updated expert advisor. Telemetry appears after the first entry attempt or transaction.'}</EmptyState>
              ) : (
                <>
                  <div className="metric-strip" role="group" aria-label="Execution quality summary">
                    <span>Success <strong>{formatPercent((executionSummary.success_rate ?? 0) * 100)}</strong></span>
                    <span>Avg abs slippage <strong>{formatNumber(executionSummary.avg_abs_slippage_points, 1)} pts</strong></span>
                    <span>Worst adverse <strong>{formatNumber(executionSummary.worst_adverse_slippage_points, 1)} pts</strong></span>
                    <span>Avg spread <strong>{formatNumber(executionSummary.avg_spread_points, 1)} pts</strong></span>
                    <span>P95 spread <strong>{formatNumber(executionSummary.p95_spread_points, 1)} pts</strong></span>
                    <span>Transactions <strong>{executionSummary.transactions || 0}</strong></span>
                  </div>
                  {executionSummary.rejections?.length ? (
                    <div className="decision-list compact-list">
                      {executionSummary.rejections.map((item) => (
                        <article key={item.reason}>
                          <div className="record-heading"><strong>{item.reason}</strong><Pill tone="warn">{item.count}</Pill></div>
                          <small>Rejected or locally blocked entry attempts in the loaded telemetry tail.</small>
                        </article>
                      ))}
                    </div>
                  ) : null}
                  {executionBySymbol.length ? (
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr><th scope="col">Symbol</th><th scope="col">Attempts</th><th scope="col">Fill success</th><th scope="col">Avg abs slippage</th><th scope="col">Worst adverse</th><th scope="col">Avg / P95 spread</th></tr>
                        </thead>
                        <tbody>
                          {executionBySymbol.map((item) => (
                            <tr key={item.symbol}>
                              <td><strong translate="no">{item.symbol}</strong></td>
                              <td>{item.attempts} · {item.failed} failed</td>
                              <td>{formatPercent((item.success_rate ?? 0) * 100)}</td>
                              <td>{formatNumber(item.avg_abs_slippage_points, 1)} pts</td>
                              <td>{formatNumber(item.worst_adverse_slippage_points, 1)} pts</td>
                              <td translate="no">{formatNumber(item.avg_spread_points, 1)} / {formatNumber(item.p95_spread_points, 1)} pts</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : null}
                  <h3>Latest Entry Attempts</h3>
                  {executionAttempts.length ? (
                    <div className="table-wrap deals-scroll" tabIndex={0} role="region" aria-label="Execution telemetry table">
                      <table>
                        <thead>
                          <tr><th scope="col">Time</th><th scope="col">Setup</th><th scope="col">Order</th><th scope="col">Intended / fill</th><th scope="col">Slippage</th><th scope="col">Spread</th><th scope="col">Result</th></tr>
                        </thead>
                        <tbody>
                          {executionAttempts.slice(0, 20).map((item, index) => {
                            const opened = item.extra_fields?.opened === 'true'
                            return (
                              <tr key={`${item.time}-${item.order || item.event}-${index}`}>
                                <td><small translate="no">{item.time}</small></td>
                                <td><strong>{item.event}</strong><small translate="no">{item.symbol} · {item.order_type} · {formatNumber(item.volume, 2)} lots</small></td>
                                <td><small translate="no">{item.order ? `#${item.order}` : 'not submitted'}</small><small>{item.transactions?.length ? `${item.transactions.length} linked` : 'no linked transaction'}</small></td>
                                <td translate="no">{formatNumber(item.intended_price, 5)} / {formatNumber(item.executed_price, 5)}</td>
                                <td className={numericValue(item.slippage_points) > 0 ? 'profit-negative' : numericValue(item.slippage_points) < 0 ? 'profit-positive' : undefined}>{formatNumber(item.slippage_points, 1)} pts</td>
                                <td>{formatNumber(item.spread_points, 1)} pts</td>
                                <td><Pill tone={opened ? 'good' : 'warn'}>{opened ? 'filled' : 'not filled'}</Pill><small>{item.retcode_description || '—'}</small></td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : <EmptyState title="No attempts in telemetry tail">Entry attempts will appear after the strategy evaluates a valid setup.</EmptyState>}
                  {executionQuality.truncated_to_tail ? <p className="muted-text">Telemetry file is large; the dashboard analyzed the latest tail only.</p> : null}
                </>
              )}
            </section>
          </section>
        )}

        {tab === 'risk' && (
          <section className="page-grid" aria-label="Risk controls">
            <section className="panel danger-panel">
              <div className="panel-header">
                <div>
                  <h2>Global Kill Switch</h2>
                  <p>Immediate control-plane intervention for every configured bot.</p>
                </div>
                <Pill tone={risk?.global_kill_switch ? 'bad' : 'good'}>{risk?.global_kill_switch ? 'Engaged' : 'Clear'}</Pill>
              </div>
              <p>Engaging this rewrites every bot control file with the EA kill switch enabled, blocks new backend starts, and leaves bots stopped when cleared.</p>
              <div className="actions">
                <button type="button" className="danger" disabled={risk?.global_kill_switch === true || busy === 'kill-on'} onClick={() => updateKillSwitch(true)}>{busy === 'kill-on' ? 'Engaging…' : 'Engage Kill Switch'}</button>
                <button type="button" disabled={risk?.global_kill_switch === false || busy === 'kill-off'} onClick={() => updateKillSwitch(false)}>{busy === 'kill-off' ? 'Clearing…' : 'Clear Kill Switch'}</button>
              </div>
            </section>

            <section className="panel danger-panel">
              <div className="panel-header">
                <div>
                  <h2>Catastrophic Floor Exception</h2>
                  <p>Manual-only, reasoned, and time-boxed liquidity-sweep exception.</p>
                </div>
                <Pill tone={catastrophicOverride.active ? 'bad' : 'good'}>{catastrophicOverride.active ? 'Active' : 'Off'}</Pill>
              </div>
              <p>The EA does not automatically assume that a drawdown is a stop-loss sweep. While active, this manual exception suspends the normal drawdown/floating-loss exits so a manually reviewed position can remain open, but the final 50% equity floor, kill switch, and news block still apply. The normal protections resume when the timer expires. It must be enabled before the normal drawdown exits close the position; it cannot recover a position after it has already been closed.</p>
              {catastrophicOverride.active && (
                <p><strong>Active until:</strong> {formatEventTime(catastrophicOverride.expires_at)}<br /><strong>Reason:</strong> {catastrophicOverride.reason || '—'}</p>
              )}
              <Field label="Manual Reason"><textarea rows="3" autoComplete="off" value={catastrophicOverrideForm.reason} onChange={(e) => setCatastrophicOverrideForm({ ...catastrophicOverrideForm, reason: e.target.value })} placeholder="Example: liquidity sweep below London low with structure still intact; reviewed spread, news, and position thesis manually" /></Field>
              <Field label="Exception Hours, Maximum 24"><input type="number" min="0.25" max="24" step="0.25" inputMode="decimal" autoComplete="off" value={catastrophicOverrideForm.hours} onChange={(e) => setCatastrophicOverrideForm({ ...catastrophicOverrideForm, hours: e.target.value })} /></Field>
              <div className="actions">
                <button type="button" className="danger" disabled={busy === 'catastrophic-override-on'} onClick={() => updateCatastrophicOverride(true)}>{busy === 'catastrophic-override-on' ? 'Enabling…' : catastrophicOverride.active ? 'Renew Exception' : 'Enable Timed Exception'}</button>
                <button type="button" disabled={!catastrophicOverride.enabled || busy === 'catastrophic-override-off'} onClick={() => updateCatastrophicOverride(false)}>{busy === 'catastrophic-override-off' ? 'Clearing…' : 'Clear Exception'}</button>
              </div>
            </section>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Portfolio & Correlation Exposure</h2>
                  <p>Account-wide open-risk visibility across symbols, USD direction, margin use, and stored H1 return correlations.</p>
                </div>
                <Pill tone={portfolioRisk?.warnings?.some((item) => item.severity === 'critical') ? 'bad' : portfolioRisk?.warnings?.length ? 'warn' : 'good'}>{portfolioRisk?.available ? `${portfolioRisk?.portfolio?.open_positions || 0} open` : 'waiting'}</Pill>
              </div>
              {portfolioRisk?.available ? (
                <>
                  <div className="stats-grid compact-stats">
                    <Card title="Estimated Stop Risk" value={formatAccountMoney(portfolioRisk.portfolio?.estimated_stop_risk)} detail={`${formatPercent(portfolioRisk.portfolio?.estimated_stop_risk_percent ?? 0)} of equity · cap ${formatPercent(portfolioRisk.configured_caps?.stop_risk_cap_percent ?? 3)}`} tone={(portfolioRisk.portfolio?.estimated_stop_risk_percent ?? 0) > (portfolioRisk.configured_caps?.stop_risk_cap_percent ?? 3) ? 'warn' : 'neutral'} />
                    <Card title="Unprotected Positions" value={portfolioRisk.portfolio?.unprotected_positions ?? 0} detail="No measurable protective stop risk" tone={(portfolioRisk.portfolio?.unprotected_positions ?? 0) ? 'warn' : 'good'} />
                    <Card title="USD Direction" value={`${portfolioRisk.portfolio?.long_usd_positions ?? 0}/${portfolioRisk.portfolio?.short_usd_positions ?? 0}`} detail="long USD / short USD positions" tone={Math.max(portfolioRisk.portfolio?.long_usd_positions ?? 0, portfolioRisk.portfolio?.short_usd_positions ?? 0) > (portfolioRisk.configured_caps?.max_same_direction_usd_positions ?? 2) ? 'warn' : 'neutral'} />
                    <Card title="Margin Use" value={formatPercent(portfolioRisk.portfolio?.margin_utilization_percent ?? 0)} detail={`warning level ${formatPercent(portfolioRisk.configured_caps?.margin_utilization_warn_percent ?? 30)}`} tone={(portfolioRisk.portfolio?.margin_utilization_percent ?? 0) > (portfolioRisk.configured_caps?.margin_utilization_warn_percent ?? 30) ? 'warn' : 'neutral'} />
                  </div>
                  {portfolioRisk.warnings?.length ? (
                    <div className="decision-list">{portfolioRisk.warnings.map((warning) => <article key={warning.message}><div className="record-heading"><strong>Portfolio warning</strong><Pill tone={warning.severity === 'critical' ? 'bad' : 'warn'}>{warning.severity}</Pill></div><p>{warning.message}</p></article>)}</div>
                  ) : <p className="muted-text">No portfolio concentration, stop-risk, margin, or high-correlation warning is currently active.</p>}
                  {portfolioRisk.portfolio?.symbol_exposure?.length ? (
                    <div className="table-wrap">
                      <table>
                        <thead><tr><th scope="col">Symbol</th><th scope="col">Positions</th><th scope="col">Directions</th><th scope="col">Volume</th><th scope="col">Stop Risk</th><th scope="col">Floating</th></tr></thead>
                        <tbody>{portfolioRisk.portfolio.symbol_exposure.map((item) => <tr key={item.symbol}><td data-label="Symbol"><strong translate="no">{item.symbol}</strong></td><td data-label="Positions">{item.positions}</td><td data-label="Directions">{item.directions.join(', ')}</td><td data-label="Volume">{item.volume}</td><td data-label="Stop Risk">{formatAccountMoney(item.estimated_stop_risk)}</td><td data-label="Floating"><Pill tone={item.floating_profit >= 0 ? 'good' : 'bad'}>{formatSignedAccountMoney(item.floating_profit)}</Pill></td></tr>)}</tbody>
                      </table>
                    </div>
                  ) : null}
                  {portfolioRisk.portfolio?.return_correlations?.length ? (
                    <div className="decision-list">
                      {portfolioRisk.portfolio.return_correlations.slice(0, 4).map((pair) => <article key={`${pair.left}-${pair.right}`}><div className="record-heading"><strong translate="no">{pair.left} / {pair.right}</strong><Pill tone={Math.abs(pair.correlation) >= 0.75 ? 'warn' : 'muted'}>{pair.correlation >= 0 ? '+' : ''}{pair.correlation}</Pill></div><small>H1 return correlation · {pair.overlap_bars} overlapping bars</small></article>)}
                    </div>
                  ) : <p className="muted-text">Statistical correlations appear when overlapping stored H1 broker/public bars are available for the open symbols. Directional USD clustering remains visible without them.</p>}
                  <div className="form-row">
                    <Field label="Stop-Risk Cap %"><input type="number" step="0.5" min="0.5" max="25" value={portfolioCapsForm.stop_risk_cap_percent} onChange={(e) => setPortfolioCapsForm({ ...portfolioCapsForm, stop_risk_cap_percent: e.target.value })} /></Field>
                    <Field label="Same-Direction USD Cap"><input type="number" min="1" max="10" value={portfolioCapsForm.max_same_direction_usd_positions} onChange={(e) => setPortfolioCapsForm({ ...portfolioCapsForm, max_same_direction_usd_positions: e.target.value })} /></Field>
                    <Field label="Margin Warning %"><input type="number" step="1" min="1" max="90" value={portfolioCapsForm.margin_utilization_warn_percent} onChange={(e) => setPortfolioCapsForm({ ...portfolioCapsForm, margin_utilization_warn_percent: e.target.value })} /></Field>
                  </div>
                  <button type="button" onClick={savePortfolioCaps} disabled={busy === 'portfolio-caps'}>{busy === 'portfolio-caps' ? 'Saving…' : 'Save Visibility Thresholds'}</button>
                  <p className="muted-text">Current enforcement is visibility-only: these thresholds generate warnings but do not yet rewrite bot risk automatically. Stop-risk estimates use broker tick value telemetry after the updated EA is reloaded.</p>
                </>
              ) : (
                <EmptyState title="Waiting for EA account positions">Attach or reload the updated EA. Portfolio exposure appears when MoneyMore_trades.json is written; positions without stops will be flagged instead of assigned fabricated risk.</EmptyState>
              )}
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <h2>Recent Risk Events</h2>
                  <p>Warnings and critical events requiring attention.</p>
                </div>
                <Pill>{recentRiskEvents.length}</Pill>
              </div>
              <div className="event-list compact">
                {recentRiskEvents.map((event) => (
                  <article key={event.id}>
                    <div className="record-heading"><strong>{event.event_type}</strong><Pill tone={event.severity === 'critical' ? 'bad' : 'warn'}>{event.severity}</Pill></div>
                    <small>{formatEventTime(event.created_at)}</small>
                    <p>{event.message}</p>
                  </article>
                ))}
                {!recentRiskEvents.length && <EmptyState title="No active risk events">Warnings and critical control events will appear here.</EmptyState>}
              </div>
            </section>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Hard Risk Rules</h2>
                  <p>Constraints enforced by the backend and expert advisor.</p>
                </div>
              </div>
              <ul className="check-list rule-list">{(risk?.hard_rules || []).map((rule) => <li key={rule}>{rule}</li>)}</ul>
              {!risk?.hard_rules?.length && <EmptyState title="Risk rules unavailable">Start the backend to load the active control-plane rules.</EmptyState>}
            </section>
          </section>
        )}

        {tab === 'backtests' && (
          <>
          <section className="two-column" aria-label="Backtesting and compilation">
            <div className="stack">
              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Compile EA</h2>
                    <p>Build project MQL5 files and install clean artifacts.</p>
                  </div>
                  <Pill tone="good">0 warnings required</Pill>
                </div>
                <p>Compile every project MQL5 file and install clean .ex5 artifacts into the active MT5 terminal.</p>
                <button type="button" className="primary" onClick={compileEa} disabled={busy === 'compile'}>{busy === 'compile' ? 'Compiling…' : 'Compile and Install EA'}</button>
                {compileResult && <pre className="output">{compileResult.stdout}</pre>}
              </section>

              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Backtest Jobs</h2>
                    <p>Strategy Tester runs started during this backend session.</p>
                  </div>
                  <Pill>{backtestJobs.length}</Pill>
                </div>
                <div className="decision-list">
                  {backtestJobs.map((job) => (
                    <article key={job.id}>
                      <div className="record-heading"><strong translate="no">{job.symbol} {job.period}</strong><Pill tone={job.status === 'completed' ? 'good' : job.status === 'failed' ? 'bad' : 'warn'}>{job.status}</Pill></div>
                      <small>{job.date_from} → {job.date_to} · Model {job.model} · {formatEventTime(job.created_at)}</small>
                      <p>{(job.output || 'Waiting for Strategy Tester output…').split('\n').slice(-8).join('\n')}</p>
                      {job.output && <details><summary>Full output</summary><pre className="output">{job.output}</pre></details>}
                    </article>
                  ))}
                  {!backtestJobs.length && <EmptyState title="No backtest jobs">Start a Strategy Tester run to validate execution behavior and record the evidence here.</EmptyState>}
                </div>
              </section>
            </div>

            <form className="panel form" onSubmit={runBacktest}>
              <div className="panel-header">
                <div>
                  <h2>Run Strategy Tester</h2>
                  <p>Use realistic tick data before drawing conclusions.</p>
                </div>
                <Pill tone="warn">Close MT5 first</Pill>
              </div>
              <Field label="Symbol"><input required name="backtest-symbol" autoComplete="off" spellCheck={false} value={backtestForm.symbol} onChange={(e) => setBacktestForm({ ...backtestForm, symbol: e.target.value })} /></Field>
              <div className="form-row">
                <Field label="Timeframe"><select name="backtest-timeframe" autoComplete="off" value={backtestForm.period} onChange={(e) => setBacktestForm({ ...backtestForm, period: e.target.value })}>{EXECUTION_TIMEFRAMES.map((tf) => <option key={tf}>{tf}</option>)}</select></Field>
                <Field label="Tick Model"><select name="tick-model" autoComplete="off" value={backtestForm.model} onChange={(e) => setBacktestForm({ ...backtestForm, model: e.target.value })}><option value="1">M1 OHLC smoke</option><option value="4">Real ticks verdict</option><option value="0">Every tick generated</option><option value="2">Open prices</option></select></Field>
              </div>
              <div className="form-row">
                <Field label="From YYYY.MM.DD"><input required name="backtest-from" autoComplete="off" inputMode="decimal" pattern="\d{4}\.\d{2}\.\d{2}" title="Use the YYYY.MM.DD format" value={backtestForm.from} onChange={(e) => setBacktestForm({ ...backtestForm, from: e.target.value })} /></Field>
                <Field label="To YYYY.MM.DD"><input required name="backtest-to" autoComplete="off" inputMode="decimal" pattern="\d{4}\.\d{2}\.\d{2}" title="Use the YYYY.MM.DD format" value={backtestForm.to} onChange={(e) => setBacktestForm({ ...backtestForm, to: e.target.value })} /></Field>
              </div>
              <Field label="Deposit"><input name="backtest-deposit" type="number" min="100" inputMode="decimal" autoComplete="off" value={backtestForm.deposit} onChange={(e) => setBacktestForm({ ...backtestForm, deposit: e.target.value })} /></Field>
              <Field label="EA Input Overrides, One per Line" hint="InpSymbols is automatically set to the selected tester symbol; add it manually only for a deliberate multi-symbol test."><textarea name="ea-inputs" rows="6" autoComplete="off" spellCheck={false} value={backtestForm.inputs} onChange={(e) => setBacktestForm({ ...backtestForm, inputs: e.target.value })} /></Field>
              <button type="submit" className="primary" disabled={busy === 'run-backtest'}>{busy === 'run-backtest' ? 'Starting…' : 'Start Backtest Job'}</button>
              <p className="muted-text">Use model 1 only for quick smoke tests. Any performance verdict requires model 4, adequate history quality, realistic costs, and out-of-sample validation.</p>
            </form>
          </section>

          <section className="panel wide" aria-label="Strategy tester reports">
            <div className="panel-header">
              <div>
                <h2>Strategy Tester Reports</h2>
                <p>Verified results parsed from the terminal report files in tester_runs. Select a run for full detail.</p>
              </div>
              <Pill>{testerReports.length}</Pill>
            </div>
            <div className="stats-grid report-summary-grid" aria-label="Stored tester report totals">
              <Card title="Total Net P&L" value={formatSignedAccountMoney(testerReportTotals.netProfit)} detail={`${testerReports.length} stored ${testerReports.length === 1 ? 'run' : 'runs'} · overlapping windows counted separately`} tone={signedTone(testerReportTotals.netProfit)} />
              <Card title="Gross Profit" value={formatAccountMoney(testerReportTotals.grossProfit)} detail={`${testerReportTotals.profitTrades} parsed winning trades`} tone={testerReportTotals.grossProfit > 0 ? 'good' : 'neutral'} />
              <Card title="Gross Loss" value={formatSignedAccountMoney(testerReportTotals.grossLoss)} detail={`${testerReportTotals.lossTrades} parsed losing trades`} tone={testerReportTotals.grossLoss < 0 ? 'bad' : 'neutral'} />
              <Card title="Trades / Deals" value={`${formatNumber(testerReportTotals.totalTrades, 0)} / ${formatNumber(testerReportTotals.totalDeals, 0)}`} detail={`${testerReportTotals.positiveRuns} positive · ${testerReportTotals.negativeRuns} negative · ${testerReportTotals.flatRuns} flat runs`} tone={testerReportTotals.negativeRuns > testerReportTotals.positiveRuns ? 'warn' : 'neutral'} />
            </div>
            <p className="muted-text report-total-note">These totals are arithmetic sums across every stored report, not account P&L. Parameter sweeps and overlapping validation windows are counted as separate evidence and can double-count the same market period.</p>
            {testerReportRiskOvershoots.length > 0 && (
              <div className="error-banner report-risk-banner">
                <strong>Loss-size warning</strong>
                <span>
                  {testerReportRiskOvershoots.length} stored {testerReportRiskOvershoots.length === 1 ? 'run has' : 'runs have'} a largest losing trade above the configured stop-risk budget.
                  {worstReportRiskOvershoot ? ` Worst case: ${worstReportRiskOvershoot.report.id} lost ${formatAccountMoney(worstReportRiskOvershoot.largestLoss)} against an approximate ${formatAccountMoney(worstReportRiskOvershoot.budget)} risk budget (${worstReportRiskOvershoot.ratio.toFixed(1)}×).` : ''}
                  {overshootsWithoutFlattenInputs ? ` ${overshootsWithoutFlattenInputs} of these reports do not have scalp/session-flatten inputs recorded, mostly because they are older validation artifacts. ` : ''}
                  Stop losses can slip during session gaps, so inspect the order/deal detail before treating any symbol comparison as conclusive.
                </span>
              </div>
            )}
            {testerReportSymbolTotals.length > 0 && (
              <div className="table-wrap report-symbol-summary">
                <table>
                  <caption>Per-symbol totals from the stored tester reports.</caption>
                  <thead>
                    <tr><th scope="col">Symbol</th><th scope="col">Runs</th><th scope="col">Net P&L</th><th scope="col">Trades</th><th scope="col">Avg Losing Trade</th><th scope="col">Largest Loss</th><th scope="col">Worst Run</th></tr>
                  </thead>
                  <tbody>
                    {testerReportSymbolTotals.map((row) => (
                      <tr key={row.symbol}>
                        <td data-label="Symbol"><strong translate="no">{row.symbol}</strong></td>
                        <td data-label="Runs">{row.runs}</td>
                        <td data-label="Net P&L"><Pill tone={signedTone(row.netProfit)}>{formatSignedAccountMoney(row.netProfit)}</Pill></td>
                        <td data-label="Trades">{formatNumber(row.totalTrades, 0)}</td>
                        <td data-label="Avg Losing Trade">{formatSignedAccountMoney(row.avgLossPerLosingTrade)}</td>
                        <td data-label="Largest Loss">{formatSignedAccountMoney(row.largestLossTrade)}</td>
                        <td data-label="Worst Run">{formatSignedAccountMoney(row.worstNetProfit)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {testerReportSymbolTotals.length > 0 && <p className="muted-text report-total-note">Compare average and worst losing-trade size only when the deposit, risk inputs, tester model, costs, and date window are the same.</p>}
            {testerReportSymbolTotals.length === 1 && testerReportSymbolTotals[0].symbol === 'XAUUSD' && (
              <p className="muted-text report-total-note">Only XAUUSD reports are currently stored in tester_runs, so this page does not yet contain evidence for a fair symbol-versus-symbol comparison.</p>
            )}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th scope="col">Run</th><th scope="col">Symbol</th><th scope="col">Window</th><th scope="col">Net Profit</th><th scope="col">Profit Factor</th><th scope="col">Win Rate</th><th scope="col">Trades</th><th scope="col">Sharpe</th></tr>
                </thead>
                <tbody>
                  {testerReports.map((report) => (
                    <tr key={report.id} className={`report-row${selectedReportId === report.id ? ' selected-report-row' : ''}`} onClick={() => selectTesterReport(report.id)}>
                      <td data-label="Run" translate="no"><button type="button" className="table-link-button" onClick={(event) => { event.stopPropagation(); selectTesterReport(report.id) }}>{report.id}</button></td>
                      <td data-label="Symbol">{report.symbol || '—'} {report.timeframe}</td>
                      <td data-label="Window"><small>{report.date_from} → {report.date_to}</small></td>
                      <td data-label="Net Profit"><Pill tone={report.net_profit > 0 ? 'good' : report.net_profit < 0 ? 'bad' : 'muted'}>{report.net_profit != null ? report.net_profit.toFixed(2) : '—'}</Pill></td>
                      <td data-label="Profit Factor">{report.profit_factor != null ? report.profit_factor.toFixed(2) : '—'}</td>
                      <td data-label="Win Rate">{report.win_rate != null ? `${report.win_rate.toFixed(1)}%` : '—'}</td>
                      <td data-label="Trades">{report.total_trades != null ? report.total_trades : '—'}</td>
                      <td data-label="Sharpe">{report.sharpe_ratio != null ? report.sharpe_ratio.toFixed(2) : '—'}</td>
                    </tr>
                  ))}
                  {!testerReports.length && <tr><td colSpan="8"><EmptyState title="No tester reports">Run the Strategy Tester; reports are read from the tester_runs directory.</EmptyState></td></tr>}
                </tbody>
              </table>
            </div>

          </section>
          </>
        )}

        {tab === 'broker' && (
          <section className="page-grid" aria-label="Broker data audit and cost intelligence">
            <div className="stats-grid">
              <Card title="Audit" value={brokerAudit?.available ? (brokerAuditRun.completed ? 'Imported' : 'Partial') : 'Missing'} detail={brokerAudit?.available ? `${brokerAudit.symbol_count} symbols · ${brokerAuditRun.row_count || 0} rows · ${brokerAuditRun.completion_state || 'unknown'}` : 'No broker audit in database'} tone={brokerAudit?.available ? (brokerAuditRun.completed ? 'good' : 'warn') : 'warn'} />
              <Card title="XAUUSD Spread P95" value={formatNumber(xauAuditSymbol?.tick_quality?.spread_p95_pts, 1)} detail="points in the sampled recent broker ticks" tone={numericValue(xauAuditSymbol?.tick_quality?.spread_p95_pts) !== null ? 'neutral' : 'muted'} />
              <Card title="XAUUSD M1 Bars" value={formatNumber(xauAuditSymbol?.history_depth?.m1_copied, 0)} detail={xauAuditSymbol?.history_depth?.m1_first ? `since ${xauAuditSymbol.history_depth.m1_first}` : 'broker history depth unavailable'} />
              <Card title="Commission / lot" value={formatNumber(xauAuditSymbol?.commission?.commission_per_lot_per_side, 2)} detail="observed per side from deal history when available" />
            </div>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Broker Audit Import</h2>
                  <p>Read-only terminal audit used to replace modeled costs with broker-specific facts.</p>
                </div>
                <div className="button-row">
                  <button type="button" className="primary" onClick={() => importBrokerAudit(false)} disabled={busy === 'import-broker-audit'}>{busy === 'import-broker-audit' ? 'Importing…' : 'Import Audit'}</button>
                  <button type="button" onClick={() => importBrokerAudit(true)} disabled={busy === 'import-partial-broker-audit'}>{busy === 'import-partial-broker-audit' ? 'Importing…' : 'Import Partial'}</button>
                </div>
              </div>
              {!brokerAudit?.available ? (
                <EmptyState title="No broker audit imported">
                  Compile <span translate="no">MoneyMoreDataAudit.mq5</span>, close MetaTrader 5, run <span translate="no">python tools/run_mt5_data_audit.py</span>, then import the generated audit. The script is read-only: it does not place, modify, or close trades.
                </EmptyState>
              ) : (
                <>
                  <dl className="kv">
                    <div><dt>Broker / server</dt><dd translate="no">{brokerAuditRun.company || '—'} · {brokerAuditRun.account_server || '—'}</dd></div>
                    <div><dt>Imported</dt><dd>{formatEventTime(brokerAuditRun.imported_at)}</dd></div>
                    <div><dt>Audit finished</dt><dd translate="no">{brokerAuditRun.finished_at || '—'}</dd></div>
                    <div><dt>Account currency</dt><dd translate="no">{brokerAuditRun.account_currency || '—'}</dd></div>
                    <div><dt>Leverage</dt><dd>{brokerAuditRun.leverage ? `1:${brokerAuditRun.leverage}` : '—'}</dd></div>
                    <div><dt>Terminal connected</dt><dd>{brokerAuditRun.connected ? 'yes' : 'no'}</dd></div>
                    <div><dt>Audit source</dt><dd><small translate="no">{brokerAuditRun.source_path}</small></dd></div>
                  </dl>
                  {!brokerAuditRun.completed ? (
                    <div className="error-banner" role="status">
                      <strong>Partial audit snapshot</strong>
                      <span>This import has no DONE marker. Treat missing sections as unknown, rerun the audit to completion, and do not use the snapshot alone for final cost assumptions.</span>
                    </div>
                  ) : null}
                  {brokerQualityAlerts.length ? (
                    <div className="error-banner" role="status">
                      <strong>Data-quality warnings</strong>
                      <span>{brokerQualityAlerts.map((alert) => `${alert.symbol}: ${alert.flags.join(', ')}`).join(' · ')}</span>
                    </div>
                  ) : <p className="muted-text">No immediate history or tick-quality warnings were detected for the priority symbols.</p>}
                  <p className="muted-text">Use this evidence before trusting tight-stop or micro-scalp tests. Yahoo futures/proxy data cannot prove broker spot execution costs.</p>
                </>
              )}
            </section>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>Symbol Cost & History Matrix</h2>
                  <p>Broker bars, sampled spread distribution, observed commission, and contract constraints.</p>
                </div>
                <Pill>{brokerAuditSymbols.length} symbols</Pill>
              </div>
              {brokerAuditSymbols.length ? (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Symbol</th>
                        <th scope="col">M1 depth</th>
                        <th scope="col">Spread median / P95</th>
                        <th scope="col">Tick sample</th>
                        <th scope="col">Commission</th>
                        <th scope="col">Contract constraints</th>
                        <th scope="col">Flags</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(priorityBrokerSymbols.length ? [...priorityBrokerSymbols, ...brokerAuditSymbols.filter((item) => !priorityBrokerSymbols.includes(item))] : brokerAuditSymbols).slice(0, 16).map((item) => (
                        <tr key={item.symbol}>
                          <td><strong translate="no">{item.symbol}</strong><small>{item.description || ' '}</small></td>
                          <td><strong>{formatNumber(item.history_depth?.m1_copied, 0)}</strong><small translate="no">{item.history_depth?.m1_first || '—'}</small></td>
                          <td translate="no">{formatNumber(item.tick_quality?.spread_median_pts, 1)} / {formatNumber(item.tick_quality?.spread_p95_pts, 1)} pts<small>max {formatNumber(item.tick_quality?.spread_max_pts, 1)} pts</small></td>
                          <td>{formatNumber(item.tick_quality?.recent_copied, 0)}<small>{item.tick_quality?.zero_or_negative_spread || 0} zero/negative</small></td>
                          <td translate="no">{formatNumber(item.commission?.commission_per_lot_per_side, 2)}<small>per lot per side</small></td>
                          <td><small translate="no">min {formatNumber(item.volume_min, 2)} · step {formatNumber(item.volume_step, 2)} · stop level {item.stops_level >= 0 ? item.stops_level : '—'}</small></td>
                          <td>{item.flags?.length ? <small>{item.flags.join('; ')}</small> : <Pill tone="good">usable data</Pill>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <EmptyState title="No symbol audit rows">Import a broker audit to populate the matrix.</EmptyState>}
            </section>

            <section className="panel wide">
              <div className="panel-header">
                <div>
                  <h2>How To Use This Evidence</h2>
                  <p>Broker-specific validation sequence before live or demo-forward automation.</p>
                </div>
                <Pill tone="warn">required before edge claims</Pill>
              </div>
              <div className="decision-list">
                <article><div className="record-heading"><strong>1. Generate the audit</strong><Pill tone="neutral">read-only</Pill></div><p>Run the audit against the exact account/server whose spreads, sessions, commission, and contract specifications will execute trades.</p></article>
                <article><div className="record-heading"><strong>2. Compare costs to stops</strong><Pill tone="warn">critical</Pill></div><p>If sampled P95 spread is a large fraction of the stop, micro-scalp expectancy is fragile even when gross-price research looks positive.</p></article>
                <article><div className="record-heading"><strong>3. Re-train on broker bars</strong><Pill tone="neutral">next step</Pill></div><p>Use broker-specific M1/M5/M15 export or tick-derived bars before treating validation as execution evidence.</p></article>
                <article><div className="record-heading"><strong>4. Shadow-test before automation</strong><Pill tone="good">capital protection</Pill></div><p>Record what the model would have done before allowing it to alter live entries or risk.</p></article>
              </div>
            </section>
          </section>
        )}

        {tab === 'chat' && (
          <section className="chat-layout" aria-label="AI chat assistant">
            <aside className="chat-sidebar">
              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Assistant</h2>
                    <p>Provider and terminal connection.</p>
                  </div>
                  <Pill tone={chatStatus?.provider_configured ? 'good' : 'warn'}>{chatStatus?.provider_configured ? 'Ready' : 'Setup needed'}</Pill>
                </div>
                <dl className="kv">
                  <div><dt>Model</dt><dd translate="no">{chatStatus?.provider ? `${chatStatus.provider.provider}/${chatStatus.provider.model}` : 'Not configured'}</dd></div>
                  <div><dt>Terminal tools</dt><dd>{chatStatus?.terminal?.available ? `${chatStatus.terminal.read_tools} read · ${chatStatus.terminal.order_tools} order` : 'Unavailable'}</dd></div>
                </dl>
                {!chatStatus?.provider_configured && (
                  <div className="chat-setup-hint">
                    <p>No AI provider is configured yet. The chat uses the same provider as the AI Governor.</p>
                    <button type="button" className="primary" onClick={(event) => selectTab('ai', event)}>Configure Provider</button>
                  </div>
                )}
                {chatStatus?.provider_configured && !chatStatus?.terminal?.available && (
                  <p className="muted-text">
                    Terminal order tools are not reachable. To enable live position data and confirmed trade actions,
                    enable the MCP server in MetaTrader (Tools → Options → MCP) and save the API key on an account.
                  </p>
                )}
                <Field label="Terminal account" hint="New chats target this account for positions and trade actions.">
                  <select name="chat-account" autoComplete="off" value={effectiveChatAccountId} onChange={(e) => setChatAccountId(e.target.value)}>
                    <option value="">First configured account</option>
                    {accounts.map((account) => (
                      <option key={account.id} value={account.id}>{account.label} ({account.environment})</option>
                    ))}
                  </select>
                </Field>
                <button type="button" className="primary" onClick={createChatSession}>New Chat</button>
              </section>

              <section className="panel">
                <div className="panel-header">
                  <div>
                    <h2>Conversations</h2>
                    <p>Recent chat sessions.</p>
                  </div>
                  <Pill>{chatSessions.length}</Pill>
                </div>
                <div className="chat-session-list">
                  {chatSessions.map((session) => (
                    <div key={session.id} className={`chat-session-item${chatActiveId === session.id ? ' active' : ''}`}>
                      <button type="button" className="chat-session-open" onClick={() => openChatSession(session.id)}>
                        <strong>{session.title}</strong>
                        <small>{formatEventTime(session.updated_at)} · {session.message_count ?? 0} messages</small>
                      </button>
                      <button type="button" className="chat-session-delete" aria-label={`Delete chat ${session.title}`} onClick={() => deleteChatSession(session.id)}>×</button>
                    </div>
                  ))}
                  {!chatSessions.length && <EmptyState title="No conversations">Start a new chat below — ask anything, or request analysis and trade actions.</EmptyState>}
                </div>
              </section>
            </aside>

            <section className="panel chat-panel">
              <div className="panel-header">
                <div>
                  <h2>Chat</h2>
                  <p>Nothing executes without your explicit approval on an action card.</p>
                </div>
                {chatStatus?.provider && <Pill tone="neutral" >{chatStatus.provider.model}</Pill>}
              </div>

              <ChatConversation
                chatStatus={chatStatus}
                chatError={chatError}
                chatMessages={chatMessages}
                chatOrphanActions={chatOrphanActions}
                chatSending={chatSending}
                chatResolving={chatResolving}
                onResolveAction={resolveChatAction}
                chatInput={chatInput}
                onInputChange={setChatInput}
                onSend={sendChatMessage}
              />
            </section>
          </section>
        )}

        {tab === 'logs' && (
          <section className="panel wide" aria-label="Control and risk event log">
            <div className="panel-header">
              <div>
                <h2>Control & Risk Events</h2>
                <p>Audit trail for backend control-plane actions.</p>
              </div>
              <Pill>{events.length}</Pill>
            </div>
            <div className="event-list">
              {events.map((event) => (
                <article key={event.id}>
                  <div className="record-heading"><strong>{event.event_type}</strong><Pill tone={event.severity === 'critical' ? 'bad' : event.severity === 'warning' ? 'warn' : 'neutral'}>{event.severity}</Pill></div>
                  <small>{formatEventTime(event.created_at)}</small>
                  <p>{event.message}</p>
                </article>
              ))}
              {!events.length && <EmptyState title="No events yet">Control actions, risk interventions, and execution events will appear here.</EmptyState>}
            </div>
          </section>
        )}
      </main>

      <nav className="app-bottomnav" aria-label="Quick navigation">
        {quickNavigation.map((item) => (
          <a
            key={item.id}
            href={item.id === 'overview' ? '/' : `/?tab=${item.id}`}
            className={tab === item.id ? 'active' : ''}
            aria-current={tab === item.id ? 'page' : undefined}
            onClick={(event) => selectTab(item.id, event)}
          >
            <NavIcon id={item.id} />
            <span>{item.id === 'chat' ? 'AI Chat' : item.label}</span>
          </a>
        ))}
        <button type="button" onClick={() => setSidebarOpen(true)} aria-label="Open full navigation">
          <span className="menu-lines" aria-hidden="true" />
          <span>More</span>
        </button>
      </nav>

      <div className="chat-dock-root">
        <button
          type="button"
          ref={chatLauncherRef}
          className="chat-launcher"
          aria-expanded={chatDockOpen}
          aria-controls="chat-dock-panel"
          onClick={toggleChatDock}
        >
          <span className="chat-launcher-icon" aria-hidden="true"><ChatBubbleIcon /></span>
          <span className="chat-launcher-copy">
            <strong>AI Chat</strong>
            <small>Commands & tasks</small>
          </span>
        </button>

        <dialog
          ref={chatDockRef}
          id="chat-dock-panel"
          className={`chat-dock${chatDockExpanded ? ' expanded' : ''}`}
          aria-labelledby="chat-dock-title"
          onCancel={(event) => { event.preventDefault(); minimizeChatDock() }}
          onClose={() => setChatDockOpen(false)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.preventDefault()
              minimizeChatDock()
            }
          }}
        >
          <div className="chat-dock-header">
            <div className="chat-dock-title-copy">
              <span className="eyebrow">Assistant</span>
              <h2 id="chat-dock-title">Command chat</h2>
              <p>Ask questions, request analysis, or prepare approval-gated tasks.</p>
            </div>
            <div className="chat-dock-controls">
              {tab !== 'chat' && <button type="button" onClick={openFullChatPage}>Full page</button>}
              <button type="button" aria-pressed={chatDockExpanded} onClick={() => setChatDockExpanded((current) => !current)}>{chatDockExpanded ? 'Compress' : 'Expand'}</button>
              <button type="button" onClick={() => minimizeChatDock()}>Minimize</button>
            </div>
          </div>

          <div className="chat-dock-sessionbar">
            <label htmlFor="chat-dock-session">Conversation</label>
            <select id="chat-dock-session" value={chatActiveId ?? ''} onChange={(event) => event.target.value && openChatSession(event.target.value)}>
              <option value="">New conversation</option>
              {chatSessions.map((session) => (
                <option key={session.id} value={session.id}>{session.title}</option>
              ))}
            </select>
            <button type="button" onClick={createChatSession}>New</button>
          </div>

          {!chatStatus?.provider_configured && (
            <div className="chat-dock-setup">
              <p>No AI provider is configured yet. Chat uses the AI Governor provider.</p>
              <button type="button" className="primary" onClick={openChatProviderSetup}>Configure Provider</button>
            </div>
          )}

          <ChatConversation
            compact
            chatStatus={chatStatus}
            chatError={chatError}
            chatMessages={chatMessages}
            chatOrphanActions={chatOrphanActions}
            chatSending={chatSending}
            chatResolving={chatResolving}
            onResolveAction={resolveChatAction}
            chatInput={chatInput}
            onInputChange={setChatInput}
            onSend={sendChatMessage}
            inputRef={chatDockInputRef}
          />
        </dialog>
      </div>
      </div>

      <TesterReportDialog
        reportId={selectedReportId}
        detail={reportDetail}
        error={reportDetailError}
        dialogRef={reportDialogRef}
        onClose={closeTesterReport}
      />

      {needsToken && (
        <div className="dialog-layer">
          <section
            className="confirm-dialog"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="token-dialog-title"
          >
            <span className="eyebrow">Authentication</span>
            <h2 id="token-dialog-title">API token required</h2>
            <p>The backend at {api.base} requires an API token. Paste it below to connect this browser. The token is stored in local storage only.</p>
            <form
              onSubmit={(e) => {
                e.preventDefault()
                saveApiToken()
              }}
            >
              <input
                type="password"
                name="api-token"
                autoComplete="off"
                placeholder="MONEYMORE_API_TOKEN"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                autoFocus
                style={{ width: '100%', marginTop: 14 }}
              />
              <div className="dialog-actions">
                <button type="submit" className="primary" disabled={!tokenInput.trim()}>Connect</button>
              </div>
            </form>
          </section>
        </div>
      )}

      {confirmation && (
        <div className="dialog-layer">
          <section
            ref={confirmDialogRef}
            className={`confirm-dialog ${confirmation.tone === 'danger' ? 'danger' : ''}`}
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="confirm-dialog-title"
            aria-describedby="confirm-dialog-message"
          >
            <span className="eyebrow">{confirmation.eyebrow}</span>
            <h2 id="confirm-dialog-title">{confirmation.title}</h2>
            <p id="confirm-dialog-message">{confirmation.message}</p>
            <div className="dialog-actions">
              <button type="button" ref={confirmCancelRef} onClick={() => closeConfirmation({ restoreFocus: true })}>Cancel</button>
              <button type="button" className={confirmation.tone === 'danger' ? 'danger' : 'primary'} onClick={confirmSelection}>{confirmation.confirmLabel}</button>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}

export default App
