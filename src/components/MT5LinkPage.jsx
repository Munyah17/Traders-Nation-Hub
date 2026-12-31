import { useCallback, useEffect, useState } from 'react'
import { api } from '../lib/api'

function Pill({ children, tone = 'neutral' }) {
  return <span className={`pill pill-${tone}`}>{children}</span>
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

const CHECK_TONE = { ok: 'good', warn: 'warn', fail: 'bad', info: 'muted' }
const CHECK_LABEL = { ok: 'OK', warn: 'Check', fail: 'Fail', info: 'Info' }
const FINDING_TONE = { error: 'bad', warn: 'warn', info: 'muted' }

function fmtBool(value, yes = 'yes', no = 'no') {
  if (value === true) return yes
  if (value === false) return no
  return '—'
}

function matchPill(match, label) {
  if (match === true) return <Pill tone="good">{label} match</Pill>
  if (match === false) return <Pill tone="bad">{label} mismatch</Pill>
  return <Pill tone="muted">{label} unknown</Pill>
}

export default function MT5LinkPage({ accounts = [] }) {
  const [selectedAccount, setSelectedAccount] = useState('')
  const [fingerprint, setFingerprint] = useState(null)
  const [checklist, setChecklist] = useState(null)
  const [reconcile, setReconcile] = useState(null)
  const [timeframes, setTimeframes] = useState(null)
  const [contracts, setContracts] = useState(null)
  const [magic, setMagic] = useState(null)
  const [serverTz, setServerTz] = useState(null)
  const [loading, setLoading] = useState(false)
  const [busyAction, setBusyAction] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const accountId = selectedAccount || (accounts.length ? String(accounts[0].id) : '')
  const query = accountId ? `?account_id=${accountId}` : ''

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    const safe = (promise, fallback) => promise.catch(() => fallback)
    const [nextFingerprint, nextChecklist, nextReconcile, nextTimeframes, nextContracts, nextMagic] = await Promise.all([
      safe(api.get(`/api/mt5/link/fingerprint${query}`), null),
      safe(api.get(`/api/mt5/link/checklist${query}`), null),
      safe(api.get(`/api/mt5/link/reconcile${query}`), null),
      safe(api.get('/api/mt5/link/timeframes'), null),
      safe(api.get(`/api/mt5/link/contracts${query}`), { contracts: [] }),
      safe(api.get('/api/mt5/link/magic/next'), null),
    ])
    if (!nextFingerprint && !nextChecklist) setError('The MT5 link endpoints are unavailable. Restart the backend to load the latest version.')
    setFingerprint(nextFingerprint)
    setServerTz(nextFingerprint?.server_timezone || null)
    setChecklist(nextChecklist)
    setReconcile(nextReconcile)
    setTimeframes(nextTimeframes)
    setContracts(nextContracts)
    setMagic(nextMagic)
    setLoading(false)
  }, [query])

  useEffect(() => { void Promise.resolve().then(load) }, [load])

  async function refreshContracts() {
    setBusyAction('contracts')
    setNotice('')
    try {
      const result = await api.post(`/api/mt5/link/contracts/refresh${query}`)
      setNotice(`Contract cache refreshed — ${result.refreshed} symbol(s) read from the terminal.`)
      await load()
    } catch (err) {
      setNotice(err?.message || 'Contract refresh failed')
    }
    setBusyAction('')
  }

  const env = fingerprint?.environment
  const live = fingerprint?.account
  const liveAccount = live?.live_account || {}
  const findings = reconcile?.findings || []
  const summary = reconcile?.summary || {}

  return (
    <section className="page-grid" aria-label="MT5 link overview">
      <div className="panel wide">
        <div className="panel-header">
          <div>
            <h2>MT5 Link</h2>
            <p>How this app and the MetaTrader 5 terminal see each other — connection health, guided setup, and drift between dashboard state and the terminal.</p>
          </div>
          <div className="form-row" style={{ alignItems: 'end' }}>
            {accounts.length > 1 && (
              <div className="field">
                <label className="field-label" htmlFor="mt5-link-account">Account</label>
                <select id="mt5-link-account" value={accountId} onChange={(e) => setSelectedAccount(e.target.value)}>
                  {accounts.map((account) => <option key={account.id} value={account.id}>{account.label}</option>)}
                </select>
              </div>
            )}
            <button type="button" onClick={load} disabled={loading}>{loading ? 'Probing…' : 'Re-probe'}</button>
            <button type="button" onClick={refreshContracts} disabled={busyAction === 'contracts'}>{busyAction === 'contracts' ? 'Refreshing…' : 'Refresh contracts'}</button>
          </div>
        </div>
        {error && <div className="error-banner" role="alert"><strong>Link data unavailable</strong><span>{error}</span></div>}
        {notice && <p className="muted-text" role="status">{notice}</p>}
      </div>

      <div className="stats-grid">
        <Card
          title="Setup Checklist"
          value={checklist ? `${checklist.ok}/${checklist.items.length} ok` : '—'}
          detail={checklist ? (checklist.ready ? 'ready — no failing checks' : `${checklist.fail} failing · ${checklist.warn} to review`) : 'not loaded'}
          tone={checklist ? (checklist.fail ? 'bad' : checklist.warn ? 'warn' : 'good') : 'neutral'}
        />
        <Card
          title="Terminal MCP"
          value={live?.connected ? `${live.tool_count} tools` : live?.mcp_configured === false ? 'No key' : 'Offline'}
          detail={live?.connected ? `${(live.read_tools || []).length} read · ${(live.order_tools || []).length} order tools advertised` : (live?.error || 'terminal unreachable or not configured')}
          tone={live?.connected ? 'good' : 'warn'}
        />
        <Card
          title="Reconciliation"
          value={reconcile ? `${findings.length} finding${findings.length === 1 ? '' : 's'}` : '—'}
          detail={reconcile ? `${summary.error || 0} errors · ${summary.warn || 0} warnings` : 'not loaded'}
          tone={summary.error ? 'bad' : summary.warn ? 'warn' : 'good'}
        />
        <Card
          title="Remote Access"
          value={env?.remote?.tunnel_config_exists ? 'Tunnel ready' : 'Local only'}
          detail={env?.remote?.public_url ? `${env.remote.public_url} — laptop must stay on` : 'no frp tunnel configured'}
          tone={env?.remote?.tunnel_config_exists ? 'good' : 'neutral'}
        />
      </div>

      <section className="panel wide" aria-label="Setup checklist">
          <div className="panel-header">
            <div>
              <h2>Familiarization Checklist</h2>
              <p>Work top to bottom; every failing item names its fix.</p>
            </div>
            {checklist && <Pill tone={checklist.ready ? 'good' : 'warn'}>{checklist.ready ? 'Ready' : 'Not ready'}</Pill>}
          </div>
          <div className="table-wrap link-checklist">
            <table>
              <thead><tr><th scope="col">Check</th><th scope="col">Status</th><th scope="col">Detail</th></tr></thead>
              <tbody>
                {(checklist?.items || []).map((item) => (
                  <tr key={item.id}>
                    <td data-label="Check"><strong>{item.title}</strong></td>
                    <td data-label="Status"><Pill tone={CHECK_TONE[item.status] || 'neutral'}>{CHECK_LABEL[item.status] || item.status}</Pill></td>
                    <td data-label="Detail">
                      {item.detail}
                      {item.fix && item.status !== 'ok' && <><br /><small className="muted-text">Fix: {item.fix}</small></>}
                    </td>
                  </tr>
                ))}
                {!checklist && <tr><td colSpan="3"><EmptyState title="Checklist unavailable">Start the backend to probe the terminal.</EmptyState></td></tr>}
              </tbody>
            </table>
          </div>
        </section>

      <section className="panel wide" aria-label="Terminal fingerprint">
          <div className="panel-header">
            <div>
              <h2>Terminal Fingerprint</h2>
              <p>What this machine and the connected terminal look like to the app.</p>
            </div>
          </div>
          {env ? (
            <>
              <div className="table-wrap">
                <table>
                  <tbody>
                    <tr><th scope="row">MQL5 root</th><td data-label="Path" translate="no" className="breakable">{env.mql5_root}</td><td data-label="Status">{env.mql5_root_exists ? <Pill tone="good">found</Pill> : <Pill tone="bad">missing</Pill>}</td></tr>
                    <tr><th scope="row">Terminal</th><td data-label="Binary" translate="no">terminal64.exe</td><td data-label="Status">{env.terminal_exists ? <Pill tone="good">found</Pill> : <Pill tone="bad">missing</Pill>}</td></tr>
                    <tr><th scope="row">MetaEditor</th><td data-label="Binary" translate="no">MetaEditor64.exe</td><td data-label="Status">{env.metaeditor_exists ? <Pill tone="good">found</Pill> : <Pill tone="warn">missing</Pill>}</td></tr>
                    <tr><th scope="row">Files bridge</th><td data-label="Path" translate="no" className="breakable">{env.files_root}</td><td data-label="Purpose"><Pill tone="muted">control + status files</Pill></td></tr>
                    <tr><th scope="row">Server clock</th><td data-label="Model">{serverTz?.note}</td><td data-label="Timezone"><Pill tone="muted">{serverTz?.model}{serverTz?.model === 'fixed' ? ` GMT+${serverTz.fixed_gmt_offset_hours}` : ''}</Pill></td></tr>
                  </tbody>
                </table>
              </div>
              <div className="table-wrap">
                <table>
                  <thead><tr><th scope="col">Expert</th><th scope="col">Deployed</th><th scope="col">Freshness</th></tr></thead>
                  <tbody>
                    {(env.experts || []).map((expert) => (
                      <tr key={expert.name}>
                        <td data-label="Expert" translate="no"><strong>{expert.name}</strong></td>
                        <td data-label="Deployed">{expert.deployed ? <Pill tone="good">.ex5 present</Pill> : <Pill tone="bad">not compiled</Pill>}</td>
                        <td data-label="Freshness">{expert.deployed ? (expert.deployed_newer_than_source ? <Pill tone="good">current</Pill> : <Pill tone="warn">older than source</Pill>) : <Pill tone="muted">—</Pill>}</td>
                      </tr>
                    ))}
                    {!(env.experts || []).length && <tr><td colSpan="3"><EmptyState title="No EA sources">mql5/Experts/MoneyMore has no .mq5 files.</EmptyState></td></tr>}
                  </tbody>
                </table>
              </div>
              {live && (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th scope="col">Live terminal</th><th scope="col">Value</th><th scope="col">Check</th></tr></thead>
                    <tbody>
                      <tr><th scope="row">Login</th><td data-label="Value" translate="no">{liveAccount.login ?? '—'}</td><td data-label="Check">{matchPill(live.login_match, 'login')}</td></tr>
                      <tr><th scope="row">Server</th><td data-label="Value" translate="no">{liveAccount.server ?? '—'}</td><td data-label="Check">{matchPill(live.server_match, 'server')}</td></tr>
                      <tr><th scope="row">Company</th><td data-label="Value">{liveAccount.company ?? '—'}</td><td data-label="Check"><Pill tone="muted">{liveAccount.currency || '—'}</Pill></td></tr>
                      <tr><th scope="row">Build</th><td data-label="Value" translate="no">{live.terminal?.build ?? '—'}</td><td data-label="Check"><Pill tone="muted">{fmtBool(live.terminal?.connected, 'connected', 'offline')}</Pill></td></tr>
                    </tbody>
                  </table>
                </div>
              )}
            </>
          ) : (
            <EmptyState title="Fingerprint unavailable">The backend did not return an environment fingerprint.</EmptyState>
          )}
      </section>

      <section className="panel wide" aria-label="State reconciliation">
        <div className="panel-header">
          <div>
            <h2>Reconciliation</h2>
            <p>Dashboard bots vs control files, EA heartbeats and live positions. Anything out of agreement is listed as a finding.</p>
          </div>
          {reconcile && <Pill tone={summary.error ? 'bad' : summary.warn ? 'warn' : 'good'}>{findings.length} findings</Pill>}
        </div>
        {findings.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th scope="col">Severity</th><th scope="col">Kind</th><th scope="col">Finding</th></tr></thead>
              <tbody>
                {findings.map((finding, index) => (
                  <tr key={`${finding.kind}-${index}`}>
                    <td data-label="Severity"><Pill tone={FINDING_TONE[finding.severity] || 'neutral'}>{finding.severity}</Pill></td>
                    <td data-label="Kind" translate="no">{finding.kind}</td>
                    <td data-label="Finding">{finding.message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th scope="col">Bot</th><th scope="col">Status</th><th scope="col">Autonomy</th><th scope="col">Magic</th><th scope="col">Execution</th><th scope="col">EA link</th><th scope="col">Control ack</th></tr>
            </thead>
            <tbody>
              {(reconcile?.bots || []).map((bot) => (
                <tr key={bot.id}>
                  <td data-label="Bot"><strong>{bot.name}</strong><small>{bot.symbols.join(', ')}</small></td>
                  <td data-label="Status"><Pill tone={bot.status === 'running' ? 'good' : 'muted'}>{bot.status}</Pill></td>
                  <td data-label="Autonomy"><Pill tone={bot.autonomy_level === 'full-autonomous' ? 'warn' : 'muted'}>{bot.autonomy_level || '—'}</Pill></td>
                  <td data-label="Magic" translate="no">{bot.magic}</td>
                  <td data-label="Execution">
                    {bot.execution_profile
                      ? (bot.execution_profile.native
                        ? <span translate="no">{bot.execution_profile.timeframe}</span>
                        : <span translate="no">{bot.execution_profile.timeframe} + {bot.execution_profile.max_position_hold_hours}h cap</span>)
                      : <Pill tone="warn">unsupported</Pill>}
                  </td>
                  <td data-label="EA link">
                    {bot.ea_connected
                      ? <Pill tone="good">heartbeat {bot.status_age_seconds != null ? `${Math.round(bot.status_age_seconds)}s` : ''}</Pill>
                      : <Pill tone={bot.status_age_seconds != null ? 'warn' : 'muted'}>{bot.status_age_seconds != null ? 'stale' : 'no status'}</Pill>}
                  </td>
                  <td data-label="Control ack">
                    {bot.acknowledged === true && <Pill tone="good">v{bot.control_version_applied}</Pill>}
                    {bot.acknowledged === false && <Pill tone="warn">wrote v{bot.control_version_written} · applied v{bot.control_version_applied ?? '—'}</Pill>}
                    {bot.acknowledged == null && <Pill tone="muted">—</Pill>}
                  </td>
                </tr>
              ))}
              {reconcile && !reconcile.bots.length && <tr><td colSpan="7"><EmptyState title="No bots">Create a bot on the Bots page to see reconciliation rows.</EmptyState></td></tr>}
              {!reconcile && <tr><td colSpan="7"><EmptyState title="Reconciliation unavailable">Start the backend to load this report.</EmptyState></td></tr>}
            </tbody>
          </table>
        </div>
        {(reconcile?.positions || []).length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th scope="col">Ticket</th><th scope="col">Symbol</th><th scope="col">Magic</th><th scope="col">Owner</th><th scope="col">Volume</th><th scope="col">Profit</th></tr></thead>
              <tbody>
                {reconcile.positions.map((position) => (
                  <tr key={position.ticket ?? `${position.symbol}-${position.magic}`}>
                    <td data-label="Ticket" translate="no">{position.ticket ?? '—'}</td>
                    <td data-label="Symbol" translate="no">{position.symbol ?? '—'}</td>
                    <td data-label="Magic" translate="no">{position.magic ?? 0}</td>
                    <td data-label="Owner">{position.owner ? position.owner : <Pill tone="warn">unclaimed</Pill>}</td>
                    <td data-label="Volume">{position.volume ?? '—'}</td>
                    <td data-label="Profit">{position.profit ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {reconcile?.positions_error && <p className="muted-text">Position read skipped: {reconcile.positions_error}</p>}
      </section>

      <section className="panel wide" aria-label="Execution contract reference">
        <div className="panel-header">
          <div>
            <h2>Execution Contract Reference</h2>
            <p>The normalization rules the app and EA share: timeframes, holding horizons, magic pool, and cached symbol contracts.</p>
          </div>
          {magic && <Pill tone="muted">next magic {magic.magic ?? 'pool exhausted'}</Pill>}
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr><th scope="col">Requested</th><th scope="col">Executes on</th><th scope="col">Holding cap</th></tr></thead>
            <tbody>
              {(timeframes?.native || []).map((tf) => (
                <tr key={tf}><td data-label="Requested" translate="no"><strong>{tf}</strong></td><td data-label="Executes on" translate="no">{tf}</td><td data-label="Holding cap">mode rules ({timeframes.max_position_hold_hours}h max)</td></tr>
              ))}
              {Object.entries(timeframes?.horizons || {}).map(([requested, profile]) => (
                <tr key={requested}><td data-label="Requested" translate="no"><strong>{requested}</strong></td><td data-label="Executes on" translate="no">{profile.timeframe}</td><td data-label="Holding cap">{profile.max_position_hold_hours}h hard cap</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th scope="col">Symbol</th><th scope="col">Digits</th><th scope="col">Point</th><th scope="col">Tick size</th><th scope="col">Vol min/step</th><th scope="col">Stops lvl</th><th scope="col">Cached</th></tr>
            </thead>
            <tbody>
              {(contracts?.contracts || []).map((contract) => (
                <tr key={contract.symbol}>
                  <td data-label="Symbol" translate="no"><strong>{contract.symbol}</strong></td>
                  <td data-label="Digits">{contract.digits ?? '—'}</td>
                  <td data-label="Point">{contract.point ?? '—'}</td>
                  <td data-label="Tick size">{contract.tick_size ?? '—'}</td>
                  <td data-label="Vol min/step">{contract.volume_min ?? '—'} / {contract.volume_step ?? '—'}</td>
                  <td data-label="Stops lvl">{contract.stops_level ?? '—'}</td>
                  <td data-label="Cached"><small className="muted-text">{contract.updated_at || '—'}</small></td>
                </tr>
              ))}
              <tr style={{ display: (contracts?.contracts || []).length ? 'none' : undefined }}>
                <td colSpan="7"><EmptyState title="No cached contracts">Refresh contracts while the terminal is connected to snapshot digits, tick size, volume steps and stop levels.</EmptyState></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </section>
  )
}
