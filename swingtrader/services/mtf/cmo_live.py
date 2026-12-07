#!/usr/bin/env python3
"""cmo_live.py — S1 stock 10:25 timer entrypoint.

The installed systemd unit (`swingtrader-cmo-bounce.service`) still runs this
file. It no longer trades anything itself: it translates the legacy CLI flags
into an argv list and delegates to `s1_live.main(['--mode', 'stock', ...])`.

The old CMO-Bounce40 executor (`_run` and its helpers) was dead since the
2026-11-20 S1 full replace and was removed. Rollback for the S1 stock leg is
`--signal current`, which also routes through `s1_live`.
"""
import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def main():
    p = argparse.ArgumentParser(description='S1 stock daily executor (10:25 timer entrypoint)')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--no-slack', action='store_true')
    p.add_argument('--handover', action='store_true')
    p.add_argument('--assume-flat', action='store_true',
                   help='accepted for backward compatibility; no-op')
    p.add_argument('--skip-gate', action='store_true')
    p.add_argument('--sig-date', help='override settled signal date (YYYY-MM-DD)')
    p.add_argument('--s1-start-date',
                   help='YYYY-MM-DD stock arming date (default: env/config S1_START_DATE)')
    p.add_argument('--signal', choices=('auto', 'current', 'ema_cmo_macd',
                                        'ema_cmo_macd_state'),
                   default='auto', help='auto: both legs=ema_cmo_macd_state')
    p.add_argument('--entry-late', choices=('off', 'stock', 'both'),
                   help='tail-end new-entry gate (default: s1_live default stock)')
    args = p.parse_args()

    import s1_live

    argv = ['--mode', 'stock']
    if args.dry_run:
        argv.append('--dry-run')
    if args.no_slack:
        argv.append('--no-slack')
    if args.handover:
        argv.append('--handover')
    if args.skip_gate:
        argv.append('--skip-gate')
    if args.sig_date:
        argv.extend(['--sig-date', args.sig_date])
    if args.signal and args.signal != 'auto':
        argv.extend(['--signal', args.signal])
    if args.entry_late:
        argv.extend(['--entry-late', args.entry_late])
    if getattr(args, 's1_start_date', None):
        argv.extend(['--s1-start-date', args.s1_start_date])
    return s1_live.main(argv)


if __name__ == '__main__':
    sys.exit(main())
