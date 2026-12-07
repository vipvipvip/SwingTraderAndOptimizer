"""Live-adapter tests for the ETF portfolio guard (no network / no DB writes)."""

import argparse
import os
import sys
import unittest
from datetime import date
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cmo_live
import executor
import s1_live


class _FakeConn:
    def close(self):
        pass


def _state(**over):
    st = {
        'hwm': 100000.0,
        'reserve': 0.0,
        'pause_sessions': 0,
        'last_session': None,
        'last_action': '',
        'swept_total': 0.0,
        'stop_count': 0,
        'sweep_hwm': 100000.0,
    }
    st.update(over)
    return st


class TestGuardAdapter(unittest.TestCase):
    def _patches(self, positions, accounts, guard_state, modes=('etf',)):
        return [
            patch.object(executor, '_wait_for_network'),
            patch.object(executor, '_wait_for_market_open', return_value=True),
            patch.object(executor, '_set_alpaca_keys'),
            patch.object(executor.config, 'GUARD_ENABLED', True),
            patch.object(executor.config, 'GUARD_MODES', modes),
            patch.object(executor.db_module, 'get_conn', return_value=_FakeConn()),
            patch.object(executor, '_get_alpaca_positions', return_value=positions),
            patch.object(executor, '_get_account', side_effect=accounts),
            patch.object(executor, 'latest_settled_daily_closes',
                         return_value={s: p['current_price'] for s, p in positions.items()}),
            patch.object(executor.db_module, 'get_guard_state',
                         return_value=(guard_state, '')),
        ]

    def _run(self, lines_of_patches, **kwargs):
        entered = []
        try:
            for p in lines_of_patches:
                entered.append(p.start())
            return executor.execute_rotation(**kwargs)
        finally:
            for p in reversed(lines_of_patches):
                p.stop()

    def test_weekly_close_stop_liquidates_dry_run_without_persisting(self):
        positions = {'AAA': {'qty': '100', 'market_value': '70000',
                             'current_price': '700'}}
        accounts = [{'equity': '100000', 'buying_power': '0', 'cash': '0'}]
        with patch.object(executor.db_module, 'save_guard_state') as save:
            lines = self._run(
                self._patches(positions, accounts, _state(reserve=40000)),
                top_symbols=['AAA'], score_detail={'AAA': {'close': 700.0}},
                mode='etf', dry_run=True)
        text = '\n'.join(lines)
        self.assertIn('Guard HWM stop', text)
        self.assertIn('DRY-RUN] SELL 100 AAA', text)
        self.assertIn('0 buys', text)
        self.assertNotIn('BUY', text)
        save.assert_not_called()

    def test_stock_config_uses_15pct_stop_and_no_sweep(self):
        stock = executor._guard_config('stock')
        self.assertAlmostEqual(stock.hwm_stop_pct, 0.15)
        self.assertEqual(stock.sweep_pct, 0.0)
        self.assertEqual(executor._guard_setting('stock', 'STOP_CHECK', 'weekly'),
                         'weekly')
        etf = executor._guard_config('etf')
        self.assertAlmostEqual(etf.hwm_stop_pct, 0.20)
        self.assertAlmostEqual(etf.sweep_pct, 0.25)

    def test_stock_weekly_stop_liquidates_dry_run_without_persisting(self):
        positions = {'AAA': {'qty': '100', 'market_value': '70000',
                             'current_price': '700'}}
        accounts = [{'equity': '70000', 'buying_power': '0', 'cash': '0'}]
        with patch.object(executor.db_module, 'save_guard_state') as save:
            lines = self._run(
                self._patches(positions, accounts, _state(),
                              modes=('etf', 'stock')),
                top_symbols=['AAA'], score_detail={'AAA': {'close': 700.0}},
                mode='stock', dry_run=True)
        text = '\n'.join(lines)
        self.assertIn('Guard HWM stop', text)
        self.assertIn('DRY-RUN] SELL 100 AAA', text)
        self.assertIn('0 buys', text)
        save.assert_not_called()

    def test_profit_sweep_preview_trims_without_persisting(self):
        positions = {'AAA': {'qty': '100', 'market_value': '130000',
                             'current_price': '1300'}}
        accounts = [{'equity': '130000', 'buying_power': '0', 'cash': '0'},
                    {'equity': '130000', 'buying_power': '0', 'cash': '0'},
                    {'equity': '130000', 'buying_power': '0', 'cash': '0'}]
        with patch.object(executor.db_module, 'save_guard_state') as save:
            lines = self._run(
                self._patches(positions, accounts, _state()),
                top_symbols=['AAA'], score_detail={'AAA': {'close': 1300.0}},
                mode='etf', dry_run=True)
        text = '\n'.join(lines)
        self.assertIn('Guard sweep $7,500.00', text)
        self.assertIn('DRY-RUN] TRIM 6 AAA', text)
        self.assertIn('Guard reserve $7,500.00', text)
        save.assert_not_called()

    def test_live_sweep_records_only_cash_actually_moved(self):
        positions = {'AAA': {'qty': '100', 'market_value': '130000',
                             'current_price': '1300'}}
        accounts = [{'equity': '130000', 'buying_power': '0', 'cash': '0'},
                    {'equity': '130000', 'buying_power': '0', 'cash': '0'},
                    {'equity': '130000', 'buying_power': '0', 'cash': '7800'}]
        fill = {'id': 'o1', 'status': 'filled', 'filled_qty': '6',
                'filled_avg_price': '1300'}
        with patch.object(executor, '_cancel_orders_for_symbol'), \
             patch.object(executor, '_cancel_all_open_orders'), \
             patch.object(executor, '_place_order', return_value=fill), \
             patch.object(executor, '_send_slack'), \
             patch.object(executor.db_module, 'get_ticker_id_from_symbol', return_value=1), \
             patch.object(executor.db_module, 'get_position',
                          return_value=(1, 'AAA', 100.0)), \
             patch.object(executor.db_module, 'adjust_position_qty'), \
             patch.object(executor.db_module, 'insert_trade'), \
             patch.object(executor.db_module, 'save_guard_state') as save:
            lines = self._run(
                self._patches(positions, accounts, _state()),
                top_symbols=['AAA'], score_detail={'AAA': {'close': 1300.0}},
                mode='etf', dry_run=False)
        text = '\n'.join(lines)
        self.assertIn('Guard sweep: $7,500.00', text)
        save.assert_called_once()
        saved = save.call_args.args[2]
        self.assertAlmostEqual(saved['reserve'], 7500.0)
        self.assertAlmostEqual(saved['swept_total'], 7500.0)
        self.assertAlmostEqual(saved['hwm'], 130000.0)


class TestOrderPlacement(unittest.TestCase):
    def test_place_order_normalizes_side_case(self):
        resp = type('Resp', (), {'status_code': 200, 'json': lambda self: {'id': 'o1'}})()
        with patch.object(executor, '_session') as session:
            session.post.return_value = resp
            executor._place_order('AAA', 3, 'SELL')
        payload = session.post.call_args.kwargs['json']
        self.assertEqual(payload['side'], 'sell')
        self.assertEqual(payload['qty'], '3')

    def test_place_order_rejects_unknown_side(self):
        with patch.object(executor, '_session') as session:
            with self.assertRaises(ValueError):
                executor._place_order('AAA', 3, 'HODL')
        session.post.assert_not_called()


class TestS1OrderFailureHandling(unittest.TestCase):
    def test_place_order_exception_is_nonfatal(self):
        lines = []
        with patch.object(executor, '_place_order', side_effect=Exception('bad side')), \
             patch.object(s1_live, '_send_slack') as slack:
            ok = s1_live._execute_order('etf', None, 'AAA', 1, 'BUY', None,
                                        'daily-entry', lines, False)
        self.assertFalse(ok)
        self.assertIn('AAA BUY order failed: bad side', '\n'.join(lines))
        slack.assert_called_once()

    def test_fill_check_exception_is_nonfatal(self):
        lines = []
        with patch.object(executor, '_place_order', return_value={'id': 'o1'}), \
             patch.object(executor, '_wait_for_fill', side_effect=Exception('timeout')), \
             patch.object(s1_live, '_send_slack') as slack:
            ok = s1_live._execute_order('etf', None, 'AAA', 1, 'SELL', None,
                                        'outside-target', lines, False)
        self.assertFalse(ok)
        self.assertIn('fill check failed after order o1', '\n'.join(lines))
        slack.assert_called_once()


class TestS1HandoverOnce(unittest.TestCase):
    def _args(self, **over):
        values = dict(mode='etf', signal='auto', dry_run=False, handover=False,
                      skip_gate=True, sig_date=date(2026, 11, 23), no_slack=True,
                      recap=False, entry_late='stock')
        values.update(over)
        return argparse.Namespace(**values)

    def _run_normal(self, mode):
        positions = {
            'AAA': {'qty': '50', 'current_price': '100',
                    'avg_entry_price': '95'},
            'BBB': {'qty': '10', 'current_price': '50',
                    'avg_entry_price': '52'},
        }
        accounts = [{'equity': '10000', 'cash': '0'},
                    {'equity': '10000', 'cash': '6000'}]
        executed = []
        patches = [
            patch.object(s1_live.db_module, 'get_conn', return_value=_FakeConn()),
            patch.object(s1_live, '_ensure_tables'),
            patch.object(executor, '_set_alpaca_keys'),
            patch.object(executor, '_wait_for_network'),
            patch.object(s1_live, '_market_check', return_value=True),
            patch.object(s1_live.db_module, 'get_all_tickers',
                         return_value=[(1, 'AAA'), (2, 'BBB')]),
            patch.object(s1_live.cmo_universe, 'get_s1_stock_universe',
                         return_value=['AAA', 'BBB']),
            patch.object(s1_live, '_claim', return_value=True),
            patch.object(s1_live, '_load_history', return_value=(None, None)),
            patch.object(s1_live, '_signals', return_value={'AAA'}),
            patch.object(s1_live, '_handover'),
            patch.object(executor, '_cancel_all_open_orders'),
            patch.object(executor, '_get_alpaca_positions',
                         side_effect=[positions, {'AAA': positions['AAA']}]),
            patch.object(executor, '_get_alpaca_positions_or_none',
                         return_value={'AAA': positions['AAA']}),
            patch.object(s1_live.db_module, 'sync_positions', return_value=(0, 0)),
            patch.object(executor, '_get_account', side_effect=accounts),
            patch.object(s1_live, '_execute_order',
                         side_effect=lambda *a, **k: executed.append(a) or True),
            patch.object(s1_live, '_send_slack'),
            patch.object(s1_live, '_record_run'),
            patch.object(s1_live, '_signals_ema_cmo_macd_state',
                         return_value=({'AAA'}, set(), set())),
        ]
        entered = [p.start() for p in patches]
        try:
            claim = entered[7]
            handover = entered[10]
            rc = s1_live._run(self._args(mode=mode))
        finally:
            for p in reversed(patches):
                p.stop()
        return rc, handover, claim, executed

    def test_normal_etf_execute_never_auto_handovers(self):
        rc, handover, claim, executed = self._run_normal('etf')
        self.assertEqual(rc, 0)
        handover.assert_not_called()
        self.assertEqual([c.args[3] for c in claim.call_args_list], ['execute'])
        self.assertEqual([c[6] for c in executed], ['outside-target', 'rebalance-add'])

    def test_normal_stock_execute_never_auto_handovers(self):
        rc, handover, claim, executed = self._run_normal('stock')
        self.assertEqual(rc, 0)
        handover.assert_not_called()
        self.assertEqual([c.args[3] for c in claim.call_args_list], ['execute'])
        self.assertEqual([c[6] for c in executed], ['outside-target', 'rebalance-add'])

    def test_explicit_handover_flag_still_runs(self):
        with patch.object(s1_live.db_module, 'get_conn', return_value=_FakeConn()), \
             patch.object(s1_live, '_ensure_tables'), \
             patch.object(executor, '_set_alpaca_keys'), \
             patch.object(executor, '_wait_for_network'), \
             patch.object(s1_live, '_market_check', return_value=True), \
             patch.object(s1_live, '_handover', return_value=True) as handover, \
             patch.object(s1_live, '_send_slack'), \
             patch.object(s1_live.db_module, 'get_all_tickers') as pool:
            rc = s1_live._run(self._args(handover=True))
        self.assertEqual(rc, 0)
        handover.assert_called_once()
        pool.assert_not_called()

    def test_handover_message_ends_with_sold_tickers(self):
        positions = {
            'BBB': {'qty': '10', 'current_price': '50',
                    'avg_entry_price': '52'},
            'AAA': {'qty': '50', 'current_price': '100',
                    'avg_entry_price': '95'},
        }
        lines = []
        executed = []
        with patch.object(executor, '_cancel_all_open_orders'), \
             patch.object(executor, '_get_alpaca_positions',
                          side_effect=[positions, {}]), \
             patch.object(s1_live, '_execute_order',
                          side_effect=lambda *a, **k: executed.append(a[2]) or True):
            ok = s1_live._handover('stock', _FakeConn(), None, False, True, lines)
        self.assertTrue(ok)
        self.assertEqual(executed, ['AAA', 'BBB'])
        self.assertEqual(lines[-1], 'AAA,BBB')

    def test_stock_entrypoint_forwards_explicit_handover(self):
        with patch.object(sys, 'argv', ['cmo_live.py', '--handover']), \
             patch.object(s1_live, 'main', return_value=0) as main:
            rc = cmo_live.main()
        self.assertEqual(rc, 0)
        self.assertEqual(main.call_args.args[0],
                         ['--mode', 'stock', '--handover'])


class TestS1EntryLateGate(unittest.TestCase):
    def _run(self, mode, targets, late, positions=None, entry_late='stock',
             s1_start_date=None, prestart=(), dry_run=False, sync_mock=None,
             final_positions=None):
        positions = positions or {}
        cash = 10000 - sum(int(p['qty']) * 100 for p in positions.values())
        account = {'equity': '10000', 'cash': str(cash)}
        executed = []
        args = argparse.Namespace(
            mode=mode, signal='auto', dry_run=dry_run, handover=False,
            skip_gate=True, sig_date=date(2026, 11, 23), no_slack=True,
            recap=False, entry_late=entry_late, s1_start_date=s1_start_date)
        patches = [
            patch.object(s1_live.db_module, 'get_conn', return_value=_FakeConn()),
            patch.object(s1_live, '_ensure_tables'),
            patch.object(executor, '_set_alpaca_keys'),
            patch.object(executor, '_wait_for_network'),
            patch.object(s1_live, '_market_check', return_value=True),
            patch.object(s1_live.db_module, 'get_all_tickers',
                         return_value=[(1, 'AAA'), (2, 'BBB')]),
            patch.object(s1_live.cmo_universe, 'get_s1_stock_universe',
                         return_value=['AAA', 'BBB']),
            patch.object(s1_live, '_claim', return_value=True),
            patch.object(s1_live, '_load_history', return_value=(None, None)),
            patch.object(s1_live, '_signals_ema_cmo_macd_state',
                         return_value=(set(targets), set(late), set(prestart))),
            patch.object(executor, '_cancel_all_open_orders'),
            patch.object(executor, '_get_alpaca_positions', return_value=positions),
            patch.object(executor, '_get_alpaca_positions_or_none',
                         return_value=(positions if final_positions is None
                                       else final_positions)),
            patch.object(s1_live.db_module, 'sync_positions',
                         sync_mock or Mock(return_value=(0, 0))),
            patch.object(executor, '_get_account',
                         side_effect=[dict(account), dict(account)]),
            patch.object(s1_live, '_price', return_value=100.0),
            patch.object(s1_live, '_execute_order',
                         side_effect=lambda *a, **k: executed.append(a) or True),
            patch.object(s1_live, '_send_slack'),
            patch.object(s1_live, '_record_run'),
        ]
        for p in patches:
            p.start()
        try:
            rc = s1_live._run(args)
        finally:
            for p in reversed(patches):
                p.stop()
        self.assertEqual(rc, 0)
        return executed

    def test_stock_skips_late_new_entry(self):
        executed = self._run('stock', ('AAA', 'BBB'), {'AAA'})
        buys = [(a[2], a[6]) for a in executed if a[4] == 'BUY']
        self.assertEqual(buys, [('BBB', 'daily-entry')])

    def test_etf_default_is_not_gated(self):
        executed = self._run('etf', ('AAA', 'BBB'), {'AAA'})
        buys = sorted(a[2] for a in executed if a[4] == 'BUY')
        self.assertEqual(buys, ['AAA', 'BBB'])

    def test_held_name_is_never_sold_or_gated(self):
        positions = {'AAA': {'qty': '50', 'current_price': '100',
                             'avg_entry_price': '95'}}
        executed = self._run('stock', ('AAA', 'BBB'), {'AAA'}, positions)
        self.assertEqual([a for a in executed if a[4] == 'SELL'], [])
        buys = [(a[2], a[6]) for a in executed if a[4] == 'BUY']
        self.assertEqual(buys, [('BBB', 'daily-entry')])

    def test_stock_skips_inherited_trend_new_entry(self):
        executed = self._run('stock', ('AAA', 'BBB'), set(), prestart=('AAA',),
                             s1_start_date=date(2026, 12, 7))
        buys = [(a[2], a[6]) for a in executed if a[4] == 'BUY']
        self.assertEqual(buys, [('BBB', 'daily-entry')])

    def test_start_date_without_inherited_trend_enters(self):
        executed = self._run('stock', ('AAA', 'BBB'), set(), prestart=(),
                             s1_start_date=date(2026, 12, 7))
        buys = sorted(a[2] for a in executed if a[4] == 'BUY')
        self.assertEqual(buys, ['AAA', 'BBB'])

    def test_etf_ignores_start_date_arming(self):
        executed = self._run('etf', ('AAA', 'BBB'), set(), prestart=('AAA',),
                             s1_start_date=date(2026, 12, 7))
        buys = sorted(a[2] for a in executed if a[4] == 'BUY')
        self.assertEqual(buys, ['AAA', 'BBB'])

    def test_live_run_syncs_positions_for_leg(self):
        positions = {'AAA': {'qty': '10', 'current_price': '100',
                             'avg_entry_price': '95'}}
        sync = Mock(return_value=(1, 0))
        self._run('stock', ('AAA',), set(), positions,
                  final_positions=positions, sync_mock=sync)
        sync.assert_called_once()
        _conn, is_etf, holdings = sync.call_args.args
        self.assertFalse(is_etf)
        self.assertEqual(holdings, {'AAA': (10, 95.0)})

    def test_dry_run_does_not_sync_positions(self):
        sync = Mock(return_value=(0, 0))
        self._run('stock', ('AAA',), set(), dry_run=True, sync_mock=sync)
        sync.assert_not_called()


class TestS1SignalSelection(unittest.TestCase):
    def test_auto_uses_state_signal_on_both_legs(self):
        for mode in ('stock', 'etf'):
            self.assertEqual(s1_live._resolve_signal(mode, 'auto'),
                             s1_live.SIGNAL_EMA_CMO_MACD_STATE)

    def test_strict_explicit_signal_is_retained(self):
        for mode in ('stock', 'etf'):
            self.assertEqual(s1_live._resolve_signal(mode, 'ema_cmo_macd'),
                             s1_live.SIGNAL_EMA_CMO_MACD)
            self.assertEqual(s1_live._resolve_signal(mode, 'ema_cmo_macd_state'),
                             s1_live.SIGNAL_EMA_CMO_MACD_STATE)

    def test_current_keeps_legacy_signal_on_both_legs(self):
        for mode in ('stock', 'etf'):
            self.assertEqual(s1_live._resolve_signal(mode, 'current'),
                             s1_live.SIGNAL_CURRENT)


if __name__ == '__main__':
    unittest.main()
