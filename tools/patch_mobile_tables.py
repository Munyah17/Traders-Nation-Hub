import io

path = "src/App.jsx"
src = io.open(path, encoding="utf-8").read()

def sub(old, new):
    global src
    assert src.count(old) == 1, f"pattern not unique/found ({src.count(old)}): {old[:90]!r}"
    src = src.replace(old, new, 1)

# ---- T1 accounts: Label/Login/Server/Status/Actions ----
sub(
'''                        <td><strong>{account.label}</strong><small>{account.environment}</small></td>
                        <td translate="no">{account.login}</td>
                        <td translate="no">{account.server}</td>
                        <td><Pill tone={toneForStatus(account.status)}>{account.status}</Pill></td>
                        <td className="actions">''',
'''                        <td data-label="Label"><strong>{account.label}</strong><small>{account.environment}</small></td>
                        <td data-label="Login" translate="no">{account.login}</td>
                        <td data-label="Server" translate="no">{account.server}</td>
                        <td data-label="Status"><Pill tone={toneForStatus(account.status)}>{account.status}</Pill></td>
                        <td data-label="Actions" className="actions">''')

# ---- T2 event-gate reports: Report/Net Profit/PF/Trades/Window ----
sub(
'''                            <td translate="no"><strong>{report.id}</strong><br /><small>{report.symbol} {report.timeframe}</small></td>
                            <td className={report.net_profit >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(report.net_profit)}</td>
                            <td>{report.profit_factor ?? '—'}</td>
                            <td>{report.total_trades ?? '—'}</td>
                            <td translate="no"><small>{report.date_from} → {report.date_to}</small></td>''',
'''                            <td data-label="Report" translate="no"><strong>{report.id}</strong><br /><small>{report.symbol} {report.timeframe}</small></td>
                            <td data-label="Net Profit" className={report.net_profit >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(report.net_profit)}</td>
                            <td data-label="PF">{report.profit_factor ?? '—'}</td>
                            <td data-label="Trades">{report.total_trades ?? '—'}</td>
                            <td data-label="Window" translate="no"><small>{report.date_from} → {report.date_to}</small></td>''')

# ---- T3 ai scorecard: Engine/Decisions/Fallbacks/Avg Forward/Direction Hits ----
sub(
'''                        <td><strong>{row.engine}</strong><small>{row.outcomes_evaluated} evaluated</small></td>
                        <td>{row.decisions}</td>
                        <td>{row.fallbacks}</td>
                        <td>{row.avg_forward_return_pct != null ? `${row.avg_forward_return_pct}%` : '—'}</td>
                        <td>{row.directional_hits + row.directional_misses > 0 ? `${row.directional_hits}/${row.directional_hits + row.directional_misses}` : '—'}</td>''',
'''                        <td data-label="Engine"><strong>{row.engine}</strong><small>{row.outcomes_evaluated} evaluated</small></td>
                        <td data-label="Decisions">{row.decisions}</td>
                        <td data-label="Fallbacks">{row.fallbacks}</td>
                        <td data-label="Avg Forward">{row.avg_forward_return_pct != null ? `${row.avg_forward_return_pct}%` : '—'}</td>
                        <td data-label="Direction Hits">{row.directional_hits + row.directional_misses > 0 ? `${row.directional_hits}/${row.directional_hits + row.directional_misses}` : '—'}</td>''')

# ---- T4 training coverage: Source/Instrument/Bars/Window ----
sub(
'''                            <td><strong>{item.source}</strong><small translate="no">{item.source_symbol}</small></td>
                            <td translate="no">{item.symbol} {item.timeframe}</td>
                            <td>{item.bars}</td>
                            <td><small translate="no">{item.first_timestamp?.slice(0, 10)} → {item.latest_timestamp?.slice(0, 10)}</small></td>''',
'''                            <td data-label="Source"><strong>{item.source}</strong><small translate="no">{item.source_symbol}</small></td>
                            <td data-label="Instrument" translate="no">{item.symbol} {item.timeframe}</td>
                            <td data-label="Bars">{item.bars}</td>
                            <td data-label="Window"><small translate="no">{item.first_timestamp?.slice(0, 10)} → {item.latest_timestamp?.slice(0, 10)}</small></td>''')

# ---- T5 revenue snapshots: Time/Account/Equity/Balance/Floating P&L/Positions ----
sub(
'''                          <td><strong translate="no">{point.timestamp}</strong></td>
                          <td translate="no">{point.account}</td>
                          <td>{formatAccountMoney(point.equity)}</td>
                          <td>{formatAccountMoney(point.balance)}</td>
                          <td>{formatSignedAccountMoney(point.floating_profit)}</td>
                          <td>{point.positions ?? '—'}</td>''',
'''                          <td data-label="Time"><strong translate="no">{point.timestamp}</strong></td>
                          <td data-label="Account" translate="no">{point.account}</td>
                          <td data-label="Equity">{formatAccountMoney(point.equity)}</td>
                          <td data-label="Balance">{formatAccountMoney(point.balance)}</td>
                          <td data-label="Floating P&L">{formatSignedAccountMoney(point.floating_profit)}</td>
                          <td data-label="Positions">{point.positions ?? '—'}</td>''')

# ---- T6 trade results: Trade/Direction/Volume/Opened/Closed/Costs/Result ----
sub(
'''                                <td><strong translate="no">{trade.symbol}</strong><small translate="no">#{trade.position_id}</small></td>
                                <td><Pill tone={trade.direction === 'buy' ? 'good' : 'bad'}>{trade.direction}</Pill></td>
                                <td>{trade.volume}</td>
                                <td><strong translate="no">{trade.open_time}</strong><small translate="no">@ {trade.open_price ?? '—'}</small></td>
                                <td>{trade.closed ? <><strong translate="no">{trade.close_time}</strong><small translate="no">@ {trade.close_price ?? '—'}</small></> : <Pill tone="muted">Open</Pill>}</td>
                                <td className={cost < 0 ? 'profit-negative' : cost > 0 ? 'profit-positive' : undefined}>{formatSignedAccountMoney(cost)}</td>
                                <td className={result === null ? undefined : result >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(result)}</td>''',
'''                                <td data-label="Trade"><strong translate="no">{trade.symbol}</strong><small translate="no">#{trade.position_id}</small></td>
                                <td data-label="Direction"><Pill tone={trade.direction === 'buy' ? 'good' : 'bad'}>{trade.direction}</Pill></td>
                                <td data-label="Volume">{trade.volume}</td>
                                <td data-label="Opened"><strong translate="no">{trade.open_time}</strong><small translate="no">@ {trade.open_price ?? '—'}</small></td>
                                <td data-label="Closed">{trade.closed ? <><strong translate="no">{trade.close_time}</strong><small translate="no">@ {trade.close_price ?? '—'}</small></> : <Pill tone="muted">Open</Pill>}</td>
                                <td data-label="Costs" className={cost < 0 ? 'profit-negative' : cost > 0 ? 'profit-positive' : undefined}>{formatSignedAccountMoney(cost)}</td>
                                <td data-label="Result" className={result === null ? undefined : result >= 0 ? 'profit-positive' : 'profit-negative'}>{formatSignedAccountMoney(result)}</td>''')

# ---- T7 tester reports: Run/Symbol/Window/Net Profit/Profit Factor/Win Rate/Trades/Sharpe ----
sub(
'''                      <td translate="no"><strong>{report.id}</strong></td>
                      <td>{report.symbol || '—'} {report.timeframe}</td>
                      <td><small>{report.date_from} → {report.date_to}</small></td>
                      <td><Pill tone={report.net_profit > 0 ? 'good' : report.net_profit < 0 ? 'bad' : 'muted'}>{report.net_profit != null ? report.net_profit.toFixed(2) : '—'}</Pill></td>
                      <td>{report.profit_factor != null ? report.profit_factor.toFixed(2) : '—'}</td>
                      <td>{report.win_rate != null ? `${report.win_rate.toFixed(1)}%` : '—'}</td>
                      <td>{report.total_trades != null ? report.total_trades : '—'}</td>
                      <td>{report.sharpe_ratio != null ? report.sharpe_ratio.toFixed(2) : '—'}</td>''',
'''                      <td data-label="Run" translate="no"><strong>{report.id}</strong></td>
                      <td data-label="Symbol">{report.symbol || '—'} {report.timeframe}</td>
                      <td data-label="Window"><small>{report.date_from} → {report.date_to}</small></td>
                      <td data-label="Net Profit"><Pill tone={report.net_profit > 0 ? 'good' : report.net_profit < 0 ? 'bad' : 'muted'}>{report.net_profit != null ? report.net_profit.toFixed(2) : '—'}</Pill></td>
                      <td data-label="Profit Factor">{report.profit_factor != null ? report.profit_factor.toFixed(2) : '—'}</td>
                      <td data-label="Win Rate">{report.win_rate != null ? `${report.win_rate.toFixed(1)}%` : '—'}</td>
                      <td data-label="Trades">{report.total_trades != null ? report.total_trades : '—'}</td>
                      <td data-label="Sharpe">{report.sharpe_ratio != null ? report.sharpe_ratio.toFixed(2) : '—'}</td>''')

# ---- T8 deals: Time/Type/Dir/Volume/Price/Profit/Balance/Comment ----
sub(
'''                              <td><small translate="no">{deal.time}</small></td>
                              <td>{deal.type}</td>
                              <td>{deal.direction || '—'}</td>
                              <td>{deal.volume || ''}</td>
                              <td translate="no">{deal.price || ''}</td>
                              <td><strong className={deal.profit > 0 ? 'profit-positive' : deal.profit < 0 ? 'profit-negative' : undefined}>{deal.profit !== 0 ? deal.profit.toFixed(2) : ''}</strong></td>
                              <td translate="no">{deal.balance != null ? deal.balance.toFixed(2) : ''}</td>
                              <td><small translate="no">{deal.comment}</small></td>''',
'''                              <td data-label="Time"><small translate="no">{deal.time}</small></td>
                              <td data-label="Type">{deal.type}</td>
                              <td data-label="Dir">{deal.direction || '—'}</td>
                              <td data-label="Volume">{deal.volume || ''}</td>
                              <td data-label="Price" translate="no">{deal.price || ''}</td>
                              <td data-label="Profit"><strong className={deal.profit > 0 ? 'profit-positive' : deal.profit < 0 ? 'profit-negative' : undefined}>{deal.profit !== 0 ? deal.profit.toFixed(2) : ''}</strong></td>
                              <td data-label="Balance" translate="no">{deal.balance != null ? deal.balance.toFixed(2) : ''}</td>
                              <td data-label="Comment"><small translate="no">{deal.comment}</small></td>''')

io.open(path, "w", encoding="utf-8").write(src)
print("data-labels injected into all 8 tables")
