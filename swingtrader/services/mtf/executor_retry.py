#!/usr/bin/env python3
"""executor_retry.py — S1 ETF 10:25 timer entrypoint.

Historically this wrapped runner's emasma score step in a retry loop. Since the
S1 full replace (2026-11-20) it no longer scores or retries anything: it
translates the legacy CLI flags into an argv list and delegates to
`s1_live.main(['--mode', 'etf', ...])`. The data-readiness gate inside s1_live is
the backstop. The filename is kept so the installed unit and documented commands
keep working; rollback for the ETF leg is `--signal current`.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    p = argparse.ArgumentParser(description='S1 ETF daily executor (10:25 timer entrypoint)')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--no-execute', action='store_true', help='recap only (no orders)')
    p.add_argument('--mode', choices=('all', 'stock', 'etf'), default='all')
    p.add_argument('--strategy', default='emasma', help=argparse.SUPPRESS)  # ignored; compat
    p.add_argument('--signal', choices=('auto', 'current', 'ema_cmo_macd',
                                        'ema_cmo_macd_state'),
                   default='auto', help='auto: both legs=ema_cmo_macd_state')
    p.add_argument('--no-slack', action='store_true')
    p.add_argument('--skip-gate', action='store_true')
    p.add_argument('--sig-date')
    p.add_argument('--s1-start-date',
                   help='YYYY-MM-DD stock arming date (default: env/config S1_START_DATE)')
    p.add_argument('--entry-late', choices=('off', 'stock', 'both'),
                   help='tail-end new-entry gate (default: s1_live default stock)')
    args = p.parse_args()

    import s1_live

    modes = ('stock', 'etf') if args.mode == 'all' else (args.mode,)
    rc = 0
    for mode in modes:
        argv = ['--mode', mode]
        if args.dry_run:
            argv.append('--dry-run')
        if args.no_slack:
            argv.append('--no-slack')
        if args.skip_gate:
            argv.append('--skip-gate')
        if args.sig_date:
            argv.extend(['--sig-date', args.sig_date])
        if args.signal and args.signal != 'auto':
            argv.extend(['--signal', args.signal])
        if args.entry_late:
            argv.extend(['--entry-late', args.entry_late])
        if args.s1_start_date:
            argv.extend(['--s1-start-date', args.s1_start_date])
        if args.no_execute:
            argv.append('--recap')
        rc = s1_live.main(argv) or rc
    return rc


if __name__ == '__main__':
    sys.exit(main())
