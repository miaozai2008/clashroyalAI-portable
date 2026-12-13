"""Minimal portable config helpers for vendored cr-rl-public inference."""
from __future__ import annotations

import copy
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(ROOT, 'cr_ai', 'configs')


class Cfg(dict):
    """dict with attribute access (cfg.env.frame_skip)."""

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError as err:
            raise AttributeError(k) from err

    def __setattr__(self, k, v):
        self[k] = v

    def __deepcopy__(self, memo):
        return _wrap(copy.deepcopy(_unwrap(self), memo))


def _wrap(o):
    if isinstance(o, dict):
        return Cfg({k: _wrap(v) for k, v in o.items()})
    if isinstance(o, list):
        return [_wrap(v) for v in o]
    return o


def _unwrap(o):
    if isinstance(o, dict):
        return {k: _unwrap(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_unwrap(v) for v in o]
    return o


def _merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _merge(a[k], v)
        else:
            a[k] = v
    return a


def repo_path(p):
    return p if os.path.isabs(p) else os.path.join(ROOT, p)
