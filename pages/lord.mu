#!/usr/bin/env python3
"""Launch the separately installed LoRD game for this node.

Version: 1.0
"""
import os
import runpy
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'lib'))
import rnsapps as ra  # noqa: E402

VERSION = '1.0'
GAME_DIR = os.path.join(ra.DATA_DIR, 'rns-lord')
GAME_PAGE = os.path.join(ra.DATA_DIR, 'rns-lord-page', 'lord.mu')


def unavailable():
    return '\n'.join([ra.heading('Legend of the Red Dragon'),
                      'The game is unavailable. Try again later.', ra.nav()])


if __name__ == '__main__':
    if not os.path.isfile(GAME_PAGE):
        ra.run(unavailable)
    else:
        os.environ['RNS_APPS_LIB'] = os.path.join(ROOT, 'lib')
        os.environ['RNS_LORD_SOCKET'] = os.path.join(GAME_DIR, 'bridge.sock')
        try:
            runpy.run_path(GAME_PAGE, run_name='__main__')
        except Exception:
            ra.log_error('lord page')
            ra.run(unavailable)
