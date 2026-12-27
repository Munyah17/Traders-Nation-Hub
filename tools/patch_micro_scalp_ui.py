import io

path = "src/App.jsx"
src = io.open(path, encoding="utf-8").read()

def sub(old, new):
    global src
    assert src.count(old) == 1, f"pattern not unique/found ({src.count(old)}): {old[:80]!r}"
    src = src.replace(old, new, 1)

# 1. emptyBot gains the new fields
sub(
'''  max_daily_loss_percent: 2,
  max_drawdown_percent: 6,
  max_positions: 2,''',
'''  max_daily_loss_percent: 2,
  max_drawdown_percent: 6,
  float_shield_percent: 1.5,
  micro_scalp_ack: false,
  max_positions: 2,''')

# 2. createBot submits the new fields
sub(
'''        max_risk_percent: Number(botForm.max_risk_percent),
        max_daily_loss_percent: Number(botForm.max_daily_loss_percent),
        max_drawdown_percent: Number(botForm.max_drawdown_percent),''',
'''        max_risk_percent: Number(botForm.max_risk_percent),
        max_daily_loss_percent: Number(botForm.max_daily_loss_percent),
        max_drawdown_percent: Number(botForm.max_drawdown_percent),
        float_shield_percent: Number(botForm.float_shield_percent),
        micro_scalp_ack: Boolean(botForm.micro_scalp_ack),''')

# 3. strategy mode dropdown gains micro-scalp with the opt-in panel
sub(
'''<Field label="Strategy Mode" hint="Scalp flattens positions shortly before the daily session close to reduce overnight gap risk. Adaptive does this automatically on M30 and lower; swing relies on longer timeframes and the maximum hold period."><select name="strategy-mode" autoComplete="off" value={botForm.strategy_mode} onChange={(e) => { setHoldingHorizon('custom'); setBotForm({ ...botForm, strategy_mode: e.target.value }) }}><option value="adaptive">Adaptive</option><option value="scalp">Scalp</option><option value="swing">Swing</option></select></Field>''',
'''<Field label="Strategy Mode" hint="Scalp flattens positions shortly before the daily session close to reduce overnight gap risk. Adaptive does this automatically on M30 and lower; swing relies on longer timeframes and the maximum hold period. Micro-scalp is the small-account guerrilla mode: tight ATR stops, fast targets, forced time exits, cost-aware spread gates — and it permits risk levels that can destroy a small account in a handful of losses."><select name="strategy-mode" autoComplete="off" value={botForm.strategy_mode} onChange={(e) => { setHoldingHorizon('custom'); setBotForm({ ...botForm, strategy_mode: e.target.value }) }}><option value="adaptive">Adaptive</option><option value="scalp">Scalp</option><option value="swing">Swing</option><option value="micro-scalp">Micro-scalp (small accounts)</option></select></Field>''')

# 4. risk input adapts its ceiling to the mode, plus the acknowledgment panel
sub(
'''                <Field label="Risk per Trade %"><input name="risk-per-trade" type="number" step="0.1" min="0.1" max="2" inputMode="decimal" autoComplete="off" value={botForm.max_risk_percent} onChange={(e) => setBotForm({ ...botForm, max_risk_percent: e.target.value })} /></Field>
                <Field label="Max Spread Points"><input name="max-spread" type="number" inputMode="numeric" autoComplete="off" value={botForm.max_spread_points} onChange={(e) => setBotForm({ ...botForm, max_spread_points: e.target.value })} /></Field>''',
'''                <Field label="Risk per Trade %" hint={botForm.strategy_mode === 'micro-scalp' ? 'Micro-scalp permits up to 30% per trade. That is the point of the mode — and the danger.' : 'Hard ceiling 5% outside micro-scalp mode.'}><input name="risk-per-trade" type="number" step="0.1" min="0.1" max={botForm.strategy_mode === 'micro-scalp' ? '30' : '5'} inputMode="decimal" autoComplete="off" value={botForm.max_risk_percent} onChange={(e) => setBotForm({ ...botForm, max_risk_percent: e.target.value })} /></Field>
                <Field label="Max Spread Points"><input name="max-spread" type="number" inputMode="numeric" autoComplete="off" value={botForm.max_spread_points} onChange={(e) => setBotForm({ ...botForm, max_spread_points: e.target.value })} /></Field>''')

# 5. the ruin-math acknowledgment panel, inserted before the submit button
sub(
'''              <button type="submit" className="primary" disabled={busy === 'create-bot'}>{busy === 'create-bot' ? 'Creating…' : 'Create Bot'}</button>''',
'''              {botForm.strategy_mode === 'micro-scalp' && (
                <div className="micro-scalp-warning" role="alert">
                  <strong>Micro-scalp ruin math — read before enabling.</strong>
                  <p>At 30% risk per trade: 3 consecutive losses cost 66% of the account, 5 losses cost 83%. At 10% risk: 3 losses cost 27%. Losing streaks of 10+ are normal in scalping even with a genuine edge — out-of-sample testing on real XAUUSD data produced a 15-trade losing streak with a profitable system. This mode is for disposable working capital only, on micro-contract symbols (XAUUSDmicro, forex micro), never rent money.</p>
                  <label className="ack-row">
                    <input type="checkbox" checked={Boolean(botForm.micro_scalp_ack)} onChange={(e) => setBotForm({ ...botForm, micro_scalp_ack: e.target.checked })} />
                    <span>I understand micro-scalp can lose most or all of this account, and I accept that risk explicitly.</span>
                  </label>
                </div>
              )}
              <button type="submit" className="primary" disabled={busy === 'create-bot' || (botForm.strategy_mode === 'micro-scalp' && !botForm.micro_scalp_ack)}>{busy === 'create-bot' ? 'Creating…' : 'Create Bot'}</button>''')

# 6. float shield field next to the other guard fields
sub(
'''                <Field label="Drawdown %"><input name="drawdown" type="number" step="0.5" inputMode="decimal" autoComplete="off" value={botForm.max_drawdown_percent} onChange={(e) => setBotForm({ ...botForm, max_drawdown_percent: e.target.value })} /></Field>''',
'''                <Field label="Drawdown %"><input name="drawdown" type="number" step="0.5" inputMode="decimal" autoComplete="off" value={botForm.max_drawdown_percent} onChange={(e) => setBotForm({ ...botForm, max_drawdown_percent: e.target.value })} /></Field>
                <Field label="Float Shield %" hint="Blocks new entries while floating loss exceeds this share of the balance. On micro accounts the default 1.5% can be a few cents — calibrate deliberately."><input name="float-shield" type="number" step="0.5" inputMode="decimal" autoComplete="off" value={botForm.float_shield_percent} onChange={(e) => setBotForm({ ...botForm, float_shield_percent: e.target.value })} /></Field>''')

io.open(path, "w", encoding="utf-8").write(src)
print("App.jsx patched")
