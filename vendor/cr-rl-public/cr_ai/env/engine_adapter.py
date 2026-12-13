"""Portable entity-class and dtype constants for vendored cr-rl-public inference."""
import numpy as np

CLS_TROOP, CLS_BUILDING, CLS_TOWER, CLS_KING, CLS_SPELL, CLS_PROJ, CLS_EFFECT = range(7)
UNIT_DTYPE = np.dtype([
    ('oid', 'i4'),
    ('uid', 'i2'),
    ('player', 'i1'),
    ('cls', 'i1'),
    ('air', 'i1'),
    ('x', 'i4'),
    ('y', 'i4'),
    ('vx', 'f4'),
    ('vy', 'f4'),
    ('hp', 'i4'),
    ('maxhp', 'i4'),
    ('deploy', 'f4'),
    ('radius', 'f4'),
    ('ab_ready', 'i1'),
    ('ab_cost', 'i1'),
])
