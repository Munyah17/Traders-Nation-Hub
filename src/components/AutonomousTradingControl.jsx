import { useState } from 'react'
import { AUTONOMY_LEVEL_OPTIONS, normalizeAutonomyLevel } from '../lib/autonomy'
import './AutonomousTradingControl.css'

function Pill({ children, tone = 'neutral' }) {
  return <span className={`pill pill-${tone}`}>{children}</span>
}

const stateMeta = {
  running: { tone: 'good', label: 'Running' },
  'waiting-for-ea': { tone: 'warn', label: 'EA offline' },
  'awaiting-control-acknowledgement': { tone: 'warn', label: 'Awaiting EA confirmation' },
  'control-written': { tone: 'warn', label: 'Control written' },
  'blocked-by-kill-switch': { tone: 'bad', label: 'Kill switch blocked' },
  paused: { tone: 'muted', label: 'Paused' },
  unconfigured: { tone: 'warn', label: 'Not configured' },
  unavailable: { tone: 'warn', label: 'Backend update required' },
}

function formatSignedR(value) {
  const number = Number(value)
  return Number.isFinite(number) ? `${number >= 0 ? '+' : ''}${number.toFixed(3)}R` : '—'
}

function formatProfitFactor(value) {
  const number = Number(value)
  return Number.isFinite(number) ? number.toFixed(2) : '—'
}

export default function AutonomousTradingControl({ autonomy, bots, accounts, busy, onStart, onPause, onChangeLevel }) {
  const [chosenBotId, setChosenBotId] = useState('')
  const fallbackBotId = autonomy?.bot_id || bots[0]?.id || ''
  const selectedBotId = chosenBotId && bots.some((bot) => String(bot.id) === chosenBotId) ? chosenBotId : String(fallbackBotId)

  const selectedBot = bots.find((bot) => String(bot.id) === selectedBotId) || null
  const selectedAccount = accounts.find((account) => String(account.id) === String(selectedBot?.account_id)) || null
  const controlsSelectedBot = Boolean(autonomy?.bot_id && selectedBot && Number(autonomy.bot_id) === Number(selectedBot.id))
  const executionState = autonomy ? (controlsSelectedBot ? autonomy.execution_state : (selectedBot?.status === 'running' ? 'control-written' : 'paused')) : 'unavailable'
  const meta = stateMeta[executionState] || stateMeta.paused
  const validation = autonomy?.validation || null
  const validationPassed = validation?.activation_eligible === true
  const configuredForSelected = Boolean(autonomy?.configured_enabled && controlsSelectedBot)
  const startDisabled = !autonomy || !selectedBot || busy === 'autonomy-start' || (configuredForSelected && selectedBot.status === 'running' && autonomy.active && !autonomy.global_kill_switch)
  const pauseDisabled = !autonomy || !selectedBot || busy === 'autonomy-pause' || (!configuredForSelected && selectedBot.status !== 'running')
  const environment = selectedAccount?.environment || autonomy?.account?.environment || 'unassigned'
  const controlFileLabel = autonomy ? (autonomy.control?.enabled ? 'enabled' : 'disabled') : 'unavailable'
  const eaBridgeLabel = autonomy ? (autonomy.ea_connected ? 'connected' : 'offline') : 'unavailable'
  const killSwitchLabel = autonomy ? (autonomy.global_kill_switch ? 'engaged' : 'clear') : 'unavailable'
  const message = autonomy
    ? (controlsSelectedBot ? autonomy.message : `${selectedBot?.name || 'This bot'} is not the stored autonomous profile yet. Start writes this selection as the configured profile.`)
    : 'The autonomy endpoint is not available on the running backend. Restart the backend after this update, then use this control.'

  return (
    <section className="panel autonomous-panel" aria-labelledby="autonomous-trading-title">
      <div className="panel-header">
        <div>
          <h2 id="autonomous-trading-title">Autonomous Trading</h2>
          <p>Persistent start/pause control for one guarded MT5 execution profile.</p>
        </div>
        <Pill tone={meta.tone}>{meta.label}</Pill>
      </div>

      <div className={`autonomy-state autonomy-state-${meta.tone}`} aria-live="polite">
        <strong>{autonomy ? (configuredForSelected ? 'Configured setting: on' : 'Configured setting: off') : 'Configured setting: unavailable'}</strong>
        <p>{message}</p>
      </div>

      <div className="autonomy-controls">
        <label className="field autonomous-bot-picker">
          <span className="field-label">Trading Profile</span>
          <select value={selectedBotId} onChange={(event) => setChosenBotId(event.target.value)} disabled={!bots.length || busy === 'autonomy-start' || busy === 'autonomy-pause'}>
            {!bots.length && <option value="">No bot profiles</option>}
            {bots.map((bot) => (
              <option key={bot.id} value={bot.id}>{bot.name} — {(bot.symbols || []).join(', ') || 'no symbols'}</option>
            ))}
          </select>
        </label>
        <label className="field autonomous-bot-picker">
          <span className="field-label">Autonomy Level</span>
          <select
            value={normalizeAutonomyLevel(selectedBot?.autonomy_level)}
            onChange={(event) => onChangeLevel?.(Number(selectedBotId), event.target.value)}
            disabled={!selectedBot || busy === 'autonomy-level' || busy === 'autonomy-start' || busy === 'autonomy-pause'}
          >
            {AUTONOMY_LEVEL_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>{option.label}</option>
            ))}
          </select>
        </label>
        <div className="autonomy-actions" role="group" aria-label="Autonomous trading controls">
          <button type="button" className="primary" disabled={startDisabled} onClick={() => onStart(Number(selectedBotId))}>
            {busy === 'autonomy-start' ? 'Starting…' : 'Start Autonomous'}
          </button>
          <button type="button" disabled={pauseDisabled} onClick={() => onPause(Number(selectedBotId))}>
            {busy === 'autonomy-pause' ? 'Pausing…' : 'Pause'}
          </button>
        </div>
      </div>

      <div className="metric-strip autonomy-metrics" role="group" aria-label="Autonomous execution status details">
        <span>Environment <strong>{environment}</strong></span>
        <span>Autonomy <strong>{normalizeAutonomyLevel(selectedBot?.autonomy_level)}</strong></span>
        <span>ATR stop/target <strong>{selectedBot?.effective_atr_stop_mult || '—'}× / {selectedBot?.effective_atr_target_mult || '—'}×</strong></span>
        <span>Control file <strong>{controlFileLabel}</strong></span>
        <span>EA bridge <strong>{eaBridgeLabel}</strong></span>
        <span>Kill switch <strong>{killSwitchLabel}</strong></span>
      </div>

      <div className={`autonomy-validation ${validationPassed ? 'passed' : 'not-passed'}`}>
        <Pill tone={validationPassed ? 'good' : 'warn'}>{validationPassed ? 'ML validation passed' : 'ML validation not passed'}</Pill>
        <p>
          {validation?.message || (autonomy ? 'No validation evidence is available.' : 'Validation state is unavailable because the autonomy endpoint did not respond.')}
          {!validationPassed && validation?.trades != null && (
            <> Latest screen: {validation.trades} trades, {formatSignedR(validation.expectancy_r)} expectancy, profit factor {formatProfitFactor(validation.profit_factor)}.</>
          )}
        </p>
      </div>

      <ul className="autonomy-facts">
        <li>Start writes <code>enabled=1</code> to the selected bot control file and records the setting in the backend.</li>
        <li>Pause writes <code>enabled=0</code>; new entries stop while break-even, trailing, time-exit, and catastrophic protections keep managing open positions.</li>
        <li>The EA still enforces spread, position-count, daily-loss, drawdown, float-shield, and maximum-holding limits. No validation claim is implied.</li>
        <li>Autonomy is a graduated ladder per bot: analysis only records signals without trading; analysis &amp; signal adds an advisory direction filter; semi-autonomous gates entries on validated ML evidence at half risk; guided autonomy fully gates entries on the shadow-champion artifact; full autonomy gives the app power of attorney — it makes and applies its own decisions from the calendar, market state, and account risk while the EA executes inside hard limits.</li>
      </ul>
    </section>
  )
}
