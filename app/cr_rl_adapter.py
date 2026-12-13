"""Adapter running Superbaaaaber/cr-rl-public checkpoints on clashroyalAI-portable."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import torch

from contracts import ActionKind, ActionV1, TargetKind, UnsupportedFrame
from enemy_ability_cost import EnemyAbilityCosts, is_ability_object
from evolution_runtime import own_evolution_states
from hero_execution import own_hero_forms, validate_hero_frame
from hero_registry import DIRECT_HERO_CARD_IDS, HEROES, VALIDATED_CARDS, HeroSpec, source_spec
from royaleviser.model import Names
from tower_telemetry import TelemetryUnavailable


@dataclass
class CrRlLoaded:
    model: Any
    cfg: Any
    place_flat: np.ndarray
    card_cls: np.ndarray
    device: str
    checkpoint_sha256: str
    checkpoint_id: str
    step: int
    kind: str
    backend: str = 'cr-rl-public'


def _sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def is_cr_rl_checkpoint(checkpoint_path: str | Path) -> bool:
    """Return True if checkpoint_path is a Superbaaaaber/cr-rl-public .pt file."""
    try:
        ck = torch.load(str(checkpoint_path), map_location='cpu', weights_only=True)
    except Exception:
        return False
    if not isinstance(ck, dict):
        return False
    cfg = ck.get('cfg')
    sd = ck.get('model')
    return (
        isinstance(cfg, dict)
        and 'env' in cfg
        and 'model' in cfg
        and isinstance(sd, dict)
        and 'noop_bias' in sd
        and 'unit_emb.weight' in sd
    )


def load_cr_rl_checkpoint(checkpoint_path: str | Path, device: str = 'cpu') -> CrRlLoaded:
    from cr_ai.config import _wrap
    from cr_ai.env import masks as M_cr
    from cr_ai.model.net import Net

    path = Path(checkpoint_path)
    digest = _sha256(path)
    ck = torch.load(str(path), map_location='cpu', weights_only=True)
    if not (isinstance(ck, dict) and isinstance(ck.get('cfg'), dict) and isinstance(ck.get('model'), dict)):
        raise ValueError(f'Not a valid cr-rl-public checkpoint: {path}')
    cfg = _wrap(ck['cfg'])
    net = Net(cfg)
    net.load_state_dict(ck['model'], strict=True)
    net.to(device).eval()
    place_flat, card_cls = M_cr.all_masks()
    step = int(ck.get('step', 0) or 0)
    kind = str(ck.get('kind', 'cr-rl'))
    return CrRlLoaded(
        model=net,
        cfg=cfg,
        place_flat=place_flat,
        card_cls=card_cls,
        device=device,
        checkpoint_sha256=digest,
        checkpoint_id=f'cr-rl:{kind}:step{step}:{digest[:12]}',
        step=step,
        kind=kind,
    )


def load_policy_checkpoint(checkpoint_path: str | Path, device: str = 'cpu') -> CrRlLoaded:
    """Load a verified cr-rl-public checkpoint."""
    return load_cr_rl_checkpoint(checkpoint_path, device=device)


def _entity_int_id(uid: Any) -> int:
    try:
        return int(str(uid), 0) if str(uid).startswith('0x') else int(uid)
    except ValueError:
        return int.from_bytes(hashlib.blake2b(str(uid).encode(), digest_size=4).digest(), 'little') & 0x7fffffff


def _infer_form_from_name(name: str, card_id: int) -> str:
    from cr_ai.env import tables as T_cr

    _, form, _ = T_cr.resolve_entity_card_form(name, card_id)
    if form:
        return form
    if not name:
        return ''
    low = name.lower()
    if '_ev1' in low or '_evo' in low:
        return 'evo'
    if 'hero' in low or (card_id >= 200000000 and card_id // 1000000 == 203):
        return 'hero'
    return ''


class CrRlPolicy:
    """Live policy wrapper for cr-rl-public checkpoints (deterministic by default)."""

    TOWER_NAMES = ('PrincessTower', 'Cannoneer', 'DaggerDuchess', 'ChefTower')
    KING_NAMES = ('KingTower', 'ChefTowerKing')
    BURST_WINDOW_TICKS = 5

    def __init__(self, loaded: CrRlLoaded, actor: int, *, sample: bool = False,
                 temperature: float = 1.0, hero_cards=None):
        from cr_ai.env import tables as T_cr
        from cr_ai.env.opponent_tracker import CollectorWatch, OpponentTracker
        from cr_ai.model.net import input_keys

        if actor not in (0, 1):
            raise UnsupportedFrame(f'invalid actor seat: {actor!r}')
        self.loaded = loaded
        self.net = loaded.model
        self.cfg = loaded.cfg
        self.dev = torch.device(loaded.device)
        self.actor = int(actor)
        self.sample = bool(sample)
        self.temperature = float(temperature)
        self.hero_cards = frozenset(VALIDATED_CARDS if hero_cards is None else hero_cards)
        self.names = Names.live()
        self.card_id_to_name = T_cr.card_id_to_name()
        self.uvoc = T_cr.unit_vocab()
        self.utab = T_cr.unit_table()
        self.spell_objs = T_cr.spell_objects()
        self.vis_fx = T_cr.visible_effects()
        self.buff_gid_to_name = T_cr.buff_gid_to_name()
        self.keys = input_keys(self.cfg)
        self.opp_tracker = OpponentTracker(self.cfg.env)
        self.enemy_ability_costs = EnemyAbilityCosts(self.buff_gid_to_name)
        self.pending_enemy_ability_costs: list[int] = []
        # Live client collector interval is 15 s (per cr-rl-public opponent_tracker.py).
        self.collector_watch = CollectorWatch(15000)
        self.session = self  # provides end_episode() lifecycle hook

        self.h: torch.Tensor | None = None
        self.c: torch.Tensor | None = None
        self.last_tick = -1
        self.deck: tuple[int, ...] | None = None
        self.evolution_loadout: tuple[tuple[int, int, str, int], ...] | None = None
        self.hero_loadout: dict[int, HeroSpec] | None = None
        self.deck_names: list[str] = []
        self.tower_max: dict[tuple[int, int], int] = {}
        self.king_fired: list[bool] = [False, False]
        self.prev_pos: dict[int, tuple[int, float, float]] = {}
        self.first_seen_tick: dict[int, int] = {}
        self.seen_opp_oids: set[int] = set()
        self.opp_last_burst: dict[tuple[str, str], int] = {}
        self.ab_uses: dict[int, list[int]] = {}
        self.last_card: str | None = None
        self.last_cell: int = -1
        self.episode_started = False

    def start_episode(self, tick: int) -> None:
        hdim = self.net.H
        self.h = torch.zeros(1, hdim, device=self.dev, dtype=torch.float32)
        self.c = torch.zeros(1, hdim, device=self.dev, dtype=torch.float32)
        self.opp_tracker.reset()
        self.enemy_ability_costs.reset()
        self.pending_enemy_ability_costs.clear()
        self.opp_tracker.tick = max(0, int(tick))
        self.collector_watch.reset()
        self.tower_max.clear()
        self.king_fired = [False, False]
        self.prev_pos.clear()
        self.first_seen_tick.clear()
        self.seen_opp_oids.clear()
        self.opp_last_burst.clear()
        self.evolution_loadout = None
        self.hero_loadout = None
        self.ab_uses.clear()
        self.last_card = None
        self.last_cell = -1
        self.episode_started = True

    def end_episode(self) -> None:
        self.h = None
        self.c = None
        self.episode_started = False

    def _canonical_card_name(self, raw_name: str | None, card_id: int | None = None) -> str:
        if card_id is not None and card_id > 0:
            mapped = self.card_id_to_name.get(int(card_id))
            if mapped:
                return mapped
            via_live = self.names.name_of(int(card_id))
            if via_live and via_live != '?':
                return via_live
        if raw_name and raw_name != '?':
            cid = self.names.id_of(raw_name)
            if cid is not None and cid in self.card_id_to_name:
                return self.card_id_to_name[cid]
            return raw_name
        return ''

    def _validate_own_frame(self, frame) -> tuple[tuple[int, ...], list[str], list[str], str | None, float]:
        if frame.tick_ms != 50 or frame.units_per_tile <= 0:
            raise UnsupportedFrame('expected 50 ms ticks and a positive coordinate scale')
        player = frame.players[self.actor]
        if not player.hand_known or not player.elixir_known or len(player.hand) != 4:
            raise UnsupportedFrame('local hand/elixir are not available')
        if not player.deck_known or len(player.deck) != 8:
            raise UnsupportedFrame("the actor's eight-card deck must be observed")
        deck_ids = []
        deck_names = []
        for raw_name in player.deck:
            cid = self.names.id_of(raw_name)
            if cid is None or raw_name == '?':
                raise UnsupportedFrame(f'unknown own card name: {raw_name!r}')
            if cid in DIRECT_HERO_CARD_IDS and cid not in self.hero_cards:
                raise UnsupportedFrame('Champion requires verified native ability state and execution')
            deck_ids.append(cid)
            deck_names.append(self._canonical_card_name(raw_name, cid))
        deck_tuple = tuple(deck_ids)
        if self.deck is not None and deck_tuple != self.deck:
            raise UnsupportedFrame('own deck changed within the same match')
        self.deck = deck_tuple
        self.deck_names = deck_names
        hand_names = [self._canonical_card_name(n, self.names.id_of(n)) for n in player.hand]
        nxt_name = self._canonical_card_name(player.next_card, self.names.id_of(player.next_card)) if player.next_card else None
        elixir = float(player.elixir_milli) / 1000.0
        return deck_tuple, deck_names, hand_names, nxt_name, elixir

    def _resolve_uid(self, name: str, fallback_card: str = '') -> int:
        from cr_ai.env import tables as T_cr

        if name in self.uvoc:
            return self.uvoc[name]
        if fallback_card and fallback_card in self.uvoc:
            return self.uvoc[fallback_card]
        if '_' in name:
            prefix = name.split('_', 1)[0]
            if prefix in self.uvoc:
                return self.uvoc[prefix]
        return T_cr.UNK

    def _collect_own_abilities(self, frame) -> tuple[list[dict], dict[int, tuple[bool, int]]]:
        """Collect validated own champion ability runtime rows (strictly actor-owned)."""
        meta = getattr(frame, 'meta', None) or {}
        hero_rt = meta.get('hero_runtime')
        if not isinstance(hero_rt, dict) or hero_rt.get('owner') != self.actor:
            return [], {}
        states = hero_rt.get('states')
        if not isinstance(states, list):
            return [], {}
        rows = []
        by_entity: dict[int, tuple[bool, int]] = {}
        for st in states:
            if not isinstance(st, dict):
                continue
            cid = st.get('source_card_id')
            ent = st.get('source_entity')
            if type(cid) is not int or cid not in self.hero_cards or type(ent) is not int:
                continue
            spec = HEROES.get(cid)
            if spec is None:
                continue
            cname = self._canonical_card_name(spec.name, spec.base_card_id or cid)
            cost = int(st.get('elixir_cost') or 0)
            phase = str(st.get('phase') or 'unknown')
            available = st.get('available') is True and phase == 'ready'
            charges = int(st.get('charges') or 0)
            cooldown_ms = int(st.get('remaining_cooldown_ms') or 0)
            # Skill itself ready (ignoring elixir): native_status 2 (Ready) or 9 (NotEnoughElixir) with charges > 0
            skill_ready = phase == 'ready' and charges > 0 and cooldown_ms == 0
            rows.append({
                'source_entity': ent,
                'source_card_id': cid,
                'card_name': cname,
                'ability_id': st.get('ability_id'),
                'cost': cost,
                'available': available,
                'skill_ready': skill_ready,
                'charges': charges,
            })
            by_entity[ent] = (skill_ready, cost)
        return rows, by_entity

    def _build_units_and_statuses(
        self, frame, own_ab_by_entity: dict[int, tuple[bool, int]]
    ) -> tuple[np.ndarray, dict[int, list[str]], np.ndarray, np.ndarray]:
        from cr_ai.env import tables as T_cr
        from cr_ai.env.engine_adapter import (
            CLS_BUILDING, CLS_KING, CLS_PROJ, CLS_SPELL, CLS_TOWER, CLS_TROOP, UNIT_DTYPE,
        )

        tick = int(frame.tick)
        scale = 1000.0 / float(frame.units_per_tile)
        rows = []
        statuses: dict[int, list[str]] = {}
        tw_ratios = [np.zeros(3, np.float32), np.zeros(3, np.float32)]
        opp_collector_ages: dict[int, int] = {}
        current_pos: dict[int, tuple[int, float, float]] = {}

        # 1. Six arena towers (strictly observed HP, cached max_hp for destroyed towers)
        # Layout matches native TOWER_LAYOUT:
        # owner 0: king (9000,3000), left (3500,6500), right (14500,6500)
        # owner 1: king (9000,29000), left (14500,25500), right (3500,25500)
        tower_coords = {
            (0, 0): (9000, 3000), (0, 1): (3500, 6500), (0, 2): (14500, 6500),
            (1, 0): (9000, 29000), (1, 1): (14500, 25500), (1, 2): (3500, 25500),
        }
        for owner in (0, 1):
            p = frame.players[owner]
            if len(p.tower_hp) != 3 or len(p.tower_max_hp) != 3:
                raise UnsupportedFrame('missing observed tower HP')
            for slot in range(3):
                hp, mhp = int(p.tower_hp[slot]), int(p.tower_max_hp[slot])
                key = (owner, slot)
                if hp == 0 and mhp == 0 and key in self.tower_max:
                    mhp = self.tower_max[key]
                if hp < 0 or mhp <= 0:
                    raise UnsupportedFrame('unknown tower HP; do not invent full-health towers')
                self.tower_max[key] = mhp
                tx, ty = tower_coords[key]
                tname = 'KingTower' if slot == 0 else 'PrincessTower'
                oid = 5000000 + owner * 3 + slot
                # Use observed live tower coordinates & tower troop name when present
                for u in frame.units:
                    if int(u.team) != owner:
                        continue
                    is_k = u.kind == 2 or u.name in self.KING_NAMES
                    is_p = u.kind == 3 or u.name in self.TOWER_NAMES
                    if slot == 0 and is_k:
                        tx, ty = int(round(u.x * scale)), int(round(u.y * scale))
                        tname = 'ChefTower' if u.name == 'ChefTowerKing' else 'KingTower'
                        oid = _entity_int_id(u.uid)
                        if u.extra.get('buffs'):
                            bnames = self._decode_buff_names(u.extra)
                            if bnames:
                                statuses[oid] = bnames
                        break
                    if slot != 0 and is_p:
                        ux = u.x * scale
                        is_left_slot = (owner == 0) == (ux < 9000.0)
                        if (slot == 1) == is_left_slot:
                            tx, ty = int(round(ux)), int(round(u.y * scale))
                            tname = u.name if u.name in self.uvoc else 'PrincessTower'
                            oid = _entity_int_id(u.uid)
                            if u.extra.get('buffs'):
                                bnames = self._decode_buff_names(u.extra)
                                if bnames:
                                    statuses[oid] = bnames
                            break
                ratio = max(0.0, min(1.0, hp / float(mhp)))
                # cr-rl-public tower ratio layout: [King, Left(x<9000 in viewer), Right(x>=9000)]
                # In world frame, owner 0 slot 1 is x=3500 (left); owner 1 slot 1 is x=14500 (viewer's right if not mirrored).
                # Align with cr-rl-public features.py: tw_own/tw_enemy are [King, Left(x<9000), Right(x>=9000)]
                if slot == 0:
                    tw_ratios[owner][0] = ratio
                    if hp < mhp:
                        self.king_fired[owner] = True
                else:
                    if tx < 9000:
                        tw_ratios[owner][1] = ratio
                    else:
                        tw_ratios[owner][2] = ratio
                    if hp <= 0:
                        self.king_fired[owner] = True
                if p.king_active is True:
                    self.king_fired[owner] = True
                cls = CLS_KING if slot == 0 else CLS_TOWER
                uid = self._resolve_uid(tname, 'KingTower' if slot == 0 else 'PrincessTower')
                rows.append((oid, uid, owner, cls, 0, tx, ty, 0.0, 0.0, hp, mhp, 0.0, 0.0, 0, 0))

        # 2. Troops & Buildings from frame.units
        equipped_heroes = {self._canonical_card_name(spec.name,base): spec
                           for base,spec in (self.hero_loadout or {}).items()}
        for u in frame.units:
            if u.kind in (2, 3) or u.name in self.TOWER_NAMES or u.name in self.KING_NAMES:
                continue
            oid = _entity_int_id(u.uid)
            owner = int(u.team)
            raw_cid = int(u.extra.get('card_id', -1))
            if owner == self.actor and raw_cid in DIRECT_HERO_CARD_IDS and raw_cid not in self.hero_cards:
                raise UnsupportedFrame('Champion requires verified native ability state and execution')
            if owner == self.actor:
                form = _infer_form_from_name(u.name, raw_cid)
                if form == 'hero':
                    identity = T_cr.entity_card_form_table().get(u.name)
                    spec = equipped_heroes.get(identity[0]) if identity else None
                    if spec is None or (identity[1] != 'hero' and not (
                            identity[1] == '' and raw_cid == spec.card_id and
                            u.extra.get('data_type') == 34 and u.name in spec.characters and
                            u.extra.get('data_id') == spec.characters[u.name])):
                        raise UnsupportedFrame(f'own special form unit is outside supported scope: {u.name}')
                if form == 'evo' and self.evolution_loadout is None:
                    raise TelemetryUnavailable('An evolved unit is visible but the reader did not report your evolution state')

            meta_u = self.utab.get(u.name) or {}
            # Some hero/spell buildings (e.g. MightyMinerBomb, BalloonHero_Bomb, RageBottle) have no HP component.
            no_hp_ok = (u.kind == 1 and (meta_u.get('hp', 0) == 0 or u.name in (
                'MightyMinerBomb', 'BalloonHero_Bomb', 'Musketeer_hero_DummyBuilding', 'RageBottle',
            )))
            if u.hp <= 0 and not no_hp_ok:
                continue
            hp = max(0, int(u.hp))
            mhp = max(hp, int(u.max_hp)) if u.max_hp > 0 else hp

            ux, uy = float(u.x) * scale, float(u.y) * scale
            velocity = u.extra.get('velocity_per_tick')
            vx, vy = ((velocity[0]*scale, velocity[1]*scale) if velocity is not None else
                      self._velocity(oid, tick, ux, uy))
            current_pos[oid] = (tick, ux, uy)
            first_t = self.first_seen_tick.setdefault(oid, tick)

            if u.name in self.vis_fx:
                cls = CLS_SPELL
            elif u.kind == 1 or meta_u.get('building'):
                cls = CLS_BUILDING
            else:
                cls = CLS_TROOP

            air = 1 if (u.flying or meta_u.get('air')) else 0
            radius = float(u.radius * scale) if u.radius > 0 else float(meta_u.get('radius') or 0.0)
            if 'deploy_remaining_ms' in u.extra:
                deploy_ms = float(u.extra['deploy_remaining_ms'])
            elif u.deploy_ticks and u.deploy_ticks > 0:
                deploy_ms = float(u.deploy_ticks * 50)
            else:
                static_dep = int(meta_u.get('deploy_ms') or 0)
                elapsed_ms = max(0, (tick - first_t) * 50)
                deploy_ms = float(max(0, static_dep - elapsed_ms)) if static_dep > 0 else 0.0

            ab_ready_flag, ab_cost = (0, 0)
            if owner == self.actor and oid in own_ab_by_entity:
                ready_bool, cost_int = own_ab_by_entity[oid]
                ab_ready_flag = 1 if ready_bool else 0
                ab_cost = cost_int

            base_card = self._canonical_card_name(None, raw_cid) if raw_cid > 0 else ''
            uid_idx = self._resolve_uid(u.name, base_card)
            rows.append((
                oid, uid_idx, owner, cls, air,
                int(round(ux)), int(round(uy)),
                vx, vy, hp, mhp, deploy_ms, radius,
                ab_ready_flag, ab_cost,
            ))

            bnames = self._decode_buff_names(u.extra, getattr(u, 'status', None))
            if bnames:
                statuses[oid] = bnames

            if owner != self.actor:
                if u.name == 'ElixirCollector':
                    opp_collector_ages[oid] = max(0, (tick - first_t) * 50)
                self._observe_enemy_object(oid, tick, u.name, raw_cid, u.extra.get('data_type'))

        # 3. Projectiles & AreaEffectObjects from native reader public_objects (type 10 & 22)
        meta = getattr(frame, 'meta', None) or {}
        seen_po_oids = set()
        for po in meta.get('public_objects') or ():
            if po.get('terminal') == 1:
                continue
            oid = _entity_int_id(po['uid'])
            seen_po_oids.add(oid)
            owner = int(po['owner'])
            name = str(po['name'])
            dtype = int(po['data_type'])
            raw_cid = int(po.get('card_id', -1))
            ux, uy = float(po['x']) * scale, float(po['y']) * scale
            vx, vy = self._velocity(oid, tick, ux, uy)
            current_pos[oid] = (tick, ux, uy)
            meta_u = self.utab.get(name) or {}
            radius = float(meta_u.get('radius') or 0.0)
            is_spell = (dtype == 22) or (name in self.spell_objs) or (name in self.vis_fx)
            cls = CLS_SPELL if is_spell else CLS_PROJ
            uid_idx = self._resolve_uid(name, self.spell_objs.get(name, ''))
            rows.append((
                oid, uid_idx, owner, cls, 0,
                int(round(ux)), int(round(uy)),
                vx, vy, 0, 0, 0.0, radius, 0, 0,
            ))
            # King tower projectile firing signals king activation
            if cls == CLS_PROJ and 'King' in name:
                self.king_fired[owner] = True
            if owner != self.actor and cls == CLS_SPELL:
                self._observe_enemy_object(oid, tick, name, raw_cid, dtype)

        # 4. Fallback: Frame.spells / Frame.projectiles in archived inputs
        for idx, sp in enumerate(getattr(frame, 'spells', ()) or ()):
            sp_uid = _entity_int_id(sp.extra.get('uid', f'spell:{sp.team}:{sp.name}:{idx}'))
            if sp_uid in seen_po_oids:
                continue
            owner = int(sp.team)
            name = str(sp.name)
            ux, uy = float(sp.x) * scale, float(sp.y) * scale
            meta_u = self.utab.get(name) or {}
            radius = float(sp.extra.get('radius', 0) * scale) if sp.extra.get('radius') else float(meta_u.get('radius') or 0.0)
            uid_idx = self._resolve_uid(name, self.spell_objs.get(name, ''))
            rows.append((sp_uid, uid_idx, owner, CLS_SPELL, 0, int(round(ux)), int(round(uy)), 0.0, 0.0, 0, 0, 0.0, radius, 0, 0))
            if owner != self.actor:
                self._observe_enemy_object(sp_uid, tick, name, int(sp.extra.get('card_id', -1)))

        for idx, pr in enumerate(getattr(frame, 'projectiles', ()) or ()):
            pr_uid = _entity_int_id(f'proj:{pr.team}:{pr.name}:{idx}')
            if pr_uid in seen_po_oids:
                continue
            owner = int(pr.team)
            name = str(pr.name or '')
            ux, uy = float(pr.x) * scale, float(pr.y) * scale
            radius = float(pr.splash * scale) if pr.splash else float((self.utab.get(name) or {}).get('radius') or 0.0)
            uid_idx = self._resolve_uid(name)
            rows.append((pr_uid, uid_idx, owner, CLS_PROJ, 0, int(round(ux)), int(round(uy)), 0.0, 0.0, 0, 0, 0.0, radius, 0, 0))

        # Prune vanished entities from velocity/first-seen caches
        self.prev_pos = current_pos
        alive_oids = set(current_pos)
        for dead in [k for k in self.first_seen_tick if k not in alive_oids]:
            del self.first_seen_tick[dead]

        # Opponent collector elixir accounting (purely public on-board age)
        gain = self.collector_watch.update(opp_collector_ages)
        if gain > 0:
            self.opp_tracker.on_collector(tick, gain)

        units_arr = np.array(rows, dtype=UNIT_DTYPE) if rows else np.zeros(0, dtype=UNIT_DTYPE)
        tw_own = tw_ratios[self.actor]
        tw_enemy = tw_ratios[1 - self.actor]
        return units_arr, statuses, tw_own, tw_enemy

    def _velocity(self, oid: int, tick: int, x: float, y: float) -> tuple[float, float]:
        prev = self.prev_pos.get(oid)
        if prev is None:
            return 0.0, 0.0
        dt = tick - prev[0]
        if dt <= 0 or dt > 20:
            return 0.0, 0.0
        return float((x - prev[1]) / dt), float((y - prev[2]) / dt)

    def _decode_buff_names(self, extra: dict, status_list=None) -> list[str]:
        names: list[str] = []
        raw_buffs = extra.get('buffs') if isinstance(extra, dict) else None
        if isinstance(raw_buffs, list):
            for b in raw_buffs:
                if not isinstance(b, dict):
                    continue
                gid = b.get('buff_id')
                if type(gid) is int and gid in self.buff_gid_to_name:
                    names.append(self.buff_gid_to_name[gid])
        if isinstance(extra, dict) and type(extra.get('invisible_count')) is int and extra['invisible_count'] > 0:
            if 'Invisibility' not in names:
                names.append('Invisibility')
        if isinstance(status_list, list):
            for item in status_list:
                if isinstance(item, (list, tuple)) and item and isinstance(item[0], str):
                    if item[0] not in names:
                        names.append(item[0])
        return names

    def _record_enemy_seen_only(self, cname: str, form: str, tick: int) -> None:
        """Record an enemy card/form discovered via a secondary ability/death object without debiting card cost."""
        from cr_ai.env.opponent_tracker import MAX_SEEN

        for idx, (existing_c, existing_f) in enumerate(self.opp_tracker.seen):
            if existing_c == cname:
                if not existing_f and form:
                    self.opp_tracker.seen[idx] = (existing_c, form)
                return
        if len(self.opp_tracker.seen) < MAX_SEEN:
            self.opp_tracker.seen.append((cname, form))
            self.opp_tracker.last_tick.setdefault(cname, tick)

    def _observe_enemy_object(self, oid: int, tick: int, obj_name: str, raw_cid: int,
                              data_type: int | None = None) -> None:
        from cr_ai.env import tables as T_cr

        if oid in self.seen_opp_oids:
            return
        self.seen_opp_oids.add(oid)
        cname, form, is_primary = T_cr.resolve_entity_card_form(obj_name, raw_cid)
        if not cname or T_cr.card_id(cname) == T_cr.UNK:
            return
        if not is_primary or is_ability_object(obj_name, data_type, raw_cid):
            self._record_enemy_seen_only(cname, form, tick)
            return
        # BarbLog rolls ~1.5 s before spawning BarbLogBarbarianHero; use a wider window
        # so projectile + spawned hero barbarian only debit BarbLog once.
        window = 60 if cname == 'BarbLog' else self.BURST_WINDOW_TICKS
        burst_key = (cname, form)
        prev_t = self.opp_last_burst.get(burst_key, -1000)
        if tick - prev_t <= window:
            return
        self.opp_last_burst[burst_key] = tick
        # Upgrade previously seen base-form entry if a hero/evo play is later observed.
        for idx, (existing_c, existing_f) in enumerate(self.opp_tracker.seen):
            if existing_c == cname and not existing_f and form:
                self.opp_tracker.seen[idx] = (existing_c, form)
                break
        self.opp_tracker.on_play(cname, form, tick, T_cr.card_cost(cname))

    def observe_public_combat(self, frame):
        self.pending_enemy_ability_costs.extend(self.enemy_ability_costs.observe(frame, 1-self.actor))

    def step(self, frame, *, pending_actions=()):
        """Run one 250 ms decision step on a live Frame and return an ActionV1 decision."""
        from cr_ai.env import features as F_cr
        from cr_ai.env import masks as M_cr
        from cr_ai.env import rasterize as R_cr
        from cr_ai.env import tables as T_cr

        t0 = time.monotonic()
        tick = int(frame.tick)
        if not self.episode_started or tick < self.last_tick:
            self.start_episode(tick)
        self.last_tick = tick
        self.observe_public_combat(frame)

        deck_ids, deck_names, hand_names, nxt_name, elixir = self._validate_own_frame(frame)
        heroes = own_hero_forms(frame, self.actor, self.names)
        if heroes is None:
            if self.hero_loadout or frame.players[self.actor].heroes:
                raise TelemetryUnavailable('Missing equipped hero slots for your deck')
            heroes = {}
        if self.hero_loadout is not None and heroes != self.hero_loadout:
            raise UnsupportedFrame('Your hero slots changed during the match')
        if not {spec.card_id for spec in heroes.values()} <= self.hero_cards:
            raise UnsupportedFrame('Hero form has not passed skill channel negotiation or validation')
        self.hero_loadout = heroes
        # Older captures can omit runtime when only a summon or a bomb remains.
        if heroes or 'hero_runtime' in frame.meta or any(
                u.team == self.actor and u.hp > 0 and u.extra.get('card_id') in DIRECT_HERO_CARD_IDS
                and source_spec(u.extra['card_id'], u.name, u.extra.get('data_id'), u.extra.get('data_type'))
                for u in frame.units):
            validate_hero_frame(frame, self.actor)
        evolution = own_evolution_states(frame, self.actor, self.names)
        if evolution is None:
            if self.evolution_loadout is not None or frame.players[self.actor].evo:
                raise TelemetryUnavailable('Missing evolution cycle progress for your deck')
            evolution = {}
        else:
            loadout = tuple(sorted((cid, state.deck_slot, state.form, state.required)
                                   for cid, state in evolution.items()))
            if self.evolution_loadout is not None and loadout != self.evolution_loadout:
                raise UnsupportedFrame('Your evolution slots changed during the match')
            self.evolution_loadout = loadout
        if heroes.keys() & evolution.keys():
            raise UnsupportedFrame('Equipping a hero and an evolution in the same slot is unsupported')
        own_ab_rows, own_ab_by_entity = self._collect_own_abilities(frame)
        self.opp_tracker.advance(tick)

        units, statuses, tw_own, tw_enemy = self._build_units_and_statuses(frame, own_ab_by_entity)
        for cost in self.pending_enemy_ability_costs:
            self.opp_tracker.on_ability(tick, cost)
        self.pending_enemy_ability_costs.clear()
        ec = self.cfg.env
        oc = self.cfg.obs
        p = self.actor
        max_units = int(oc.get('max_units', 128))

        gi, gf = R_cr.rasterize(units, p)
        ent_id, ent_num = R_cr.entities(units, p, max_units)
        ent_ext = R_cr.entity_status(units, statuses, max_units)

        opp_elixir_est = self.opp_tracker.elixir_estimate(tick)
        king_fired_pair = (self.king_fired[p], self.king_fired[1 - p]) if oc.get('king_shots', False) else None
        scal = F_cr.scalars(tick, elixir, tw_own, tw_enemy, opp_elixir_est, ec, king_fired=king_fired_pair)

        evolution_by_name = {deck_names[state.deck_slot]: state for state in evolution.values()}
        heroes_by_name = {name for cid, name in zip(deck_ids, deck_names) if cid in heroes}
        forms = dict.fromkeys(evolution_by_name, 'evo') | dict.fromkeys(heroes_by_name, 'hero')
        min_deploy_tick = int(ec.get('min_deploy_tick', 90))
        pending_cards = {getattr(pa, 'card_name', None) for pa in pending_actions}
        playable = [
            bool(
                tick >= min_deploy_tick
                and hand_names[i]
                and hand_names[i] not in pending_cards
                and elixir >= T_cr.card_cost(hand_names[i])
            )
            for i in range(4)
        ]
        hand_id, hand_form, hand_num = F_cr.hand_features(
            hand_names, nxt_name, forms, elixir, elixir, tick, ec,
            float(oc.get('wait_norm_s', 10.0)), playable,
        )
        h_ext = np.zeros((F_cr.N_HAND, F_cr.FORM_EXT), np.float32)
        for i, name in enumerate([*hand_names, nxt_name]):
            state = evolution_by_name.get(name)
            if state is not None:
                h_ext[i] = [float(state.ready), state.progress / state.required]
            elif name in heroes_by_name:
                h_ext[i] = [1.0, 1.0]
        deck_id, deck_form = F_cr.deck_features(deck_names, forms)

        opp_id, opp_form, opp_num = self.opp_tracker.features(
            tick, T_cr.card_id, F_cr.form_id, float(oc.get('since_norm_s', 30.0)),
        )
        o_ext = self.opp_tracker.ext_features(F_cr.form_charge)

        K = int(ec.get('max_abilities', 2))
        ab_id = np.zeros(K, np.int16)
        ab_num = np.zeros((K, 2), np.float32)
        ab_ext = np.zeros((K, F_cr.AB_EXT), np.float32)
        ab_ext[:, 2] = 1.0
        for idx, row in enumerate(own_ab_rows[:K]):
            ab_id[idx] = T_cr.card_id(row['card_name'])
            can_press = bool(tick >= min_deploy_tick and row['available'] and elixir >= row['cost'])
            ab_num[idx] = [1.0 if can_press else 0.0, row['cost'] / 10.0]
            uses, last_t = self.ab_uses.get(row['source_entity'], [0, -1])
            ab_ext[idx] = F_cr.ability_ext(row['skill_ready'], uses, last_t, tick)

        pend_id = np.zeros(F_cr.MAX_PEND, np.int16)
        pend_num = np.zeros((F_cr.MAX_PEND, 3), np.float32)
        for i, pa in enumerate(list(pending_actions)[:F_cr.MAX_PEND]):
            cname = self._canonical_card_name(getattr(pa, 'card_name', None))
            pend_id[i] = T_cr.card_id(cname)
            req = getattr(pa, 'request', None) or {}
            px = float(req.get('x', 9000)) / 18000.0
            py_world = float(req.get('y', 16000))
            py = ((32000.0 - py_world) if p == 1 else py_world) / 32000.0
            rem = max(0.0, float(getattr(pa, 'due_tick', tick) - tick)) / 20.0
            pend_num[i] = [px, py, min(1.0, rem)]

        last_id = np.array([T_cr.card_id(self.last_card)], np.int16)
        lx, ly = F_cr.cell_xy(self.last_cell)
        last_num = np.array([lx, ly], np.float32)

        tstate = M_cr.tower_state(units, p)
        card_mask = np.zeros(5 + K, bool)
        card_mask[0] = True
        for i in range(4):
            if playable[i] and hand_id[i] > 0:
                if self.loaded.place_flat[self.loaded.card_cls[hand_id[i]], p, tstate].any():
                    card_mask[1 + i] = True
        for idx, row in enumerate(own_ab_rows[:K]):
            if tick >= min_deploy_tick and row['available'] and elixir >= row['cost']:
                card_mask[5 + idx] = True

        obs_np = {
            'gi': gi[None],
            'gf': gf[None],
            'scal': scal[None],
            'hand_id': hand_id[None],
            'hand_form': hand_form[None],
            'hand_num': hand_num[None],
            'deck_id': deck_id[None],
            'deck_form': deck_form[None],
            'opp_id': opp_id[None],
            'opp_form': opp_form[None],
            'opp_num': opp_num[None],
            'ab_id': ab_id[None],
            'ab_num': ab_num[None],
            'pend_id': pend_id[None],
            'pend_num': pend_num[None],
            'last_id': last_id[None],
            'last_num': last_num[None],
            'card_mask': card_mask[None],
            'tstate': np.array([tstate], np.int64),
            'ent_id': ent_id[None],
            'ent_num': ent_num[None],
            'ab_ext': ab_ext[None],
            'hand_ext': h_ext[None],
            'opp_ext': o_ext[None],
            'ent_ext': ent_ext[None],
        }
        obs_t = {k: torch.as_tensor(obs_np[k], device=self.dev) for k in self.keys if k in obs_np}

        with torch.no_grad():
            out, (self.h, self.c) = self.net(obs_t, (self.h, self.c))
            value = float(out['value'].float().item())
            if tick < min_deploy_tick:
                return None
            pol = self.net.policy_logits(out['card'].float())[0]
            if self.sample:
                probs = torch.softmax(pol / max(0.05, self.temperature), dim=-1)
                sel = int(torch.multinomial(probs, 1).item())
            else:
                sel = int(pol.argmax(dim=-1).item())

            actions: list[ActionV1] = []
            if 1 <= sel <= 4 and card_mask[sel]:
                slot = sel - 1
                sel_t = torch.tensor([sel], device=self.dev, dtype=torch.long)
                place = self.net.place_logits(out, sel_t).float()[0]
                hid = int(hand_id[slot])
                pm = torch.as_tensor(
                    self.loaded.place_flat[self.loaded.card_cls[hid], p, tstate],
                    device=self.dev,
                )
                place = place.masked_fill(~pm, -1e9)
                if self.sample:
                    p_probs = torch.softmax(place / max(0.05, self.temperature), dim=-1)
                    cell = int(torch.multinomial(p_probs, 1).item())
                else:
                    cell = int(place.argmax(dim=-1).item())
                cx, cy_view = cell % 18, cell // 18
                row_world = cy_view if p == 0 else (31 - cy_view)
                cname = hand_names[slot]
                cid = self.names.id_of(frame.players[self.actor].hand[slot])
                if cid is None:
                    raise UnsupportedFrame(f'unknown hand card id for {cname!r}')
                self.last_card = cname
                self.last_cell = cell
                state = evolution.get(cid)
                metadata = {'evolution_ready': state.ready} if state else {}
                if cid in heroes:
                    metadata['hero_form_card_id'] = heroes[cid].card_id
                actions.append(ActionV1(
                    owner=p,
                    kind=ActionKind.PLAY_CARD,
                    hand_slot=slot,
                    card_id=int(cid),
                    target_kind=TargetKind.GRID,
                    target_grid=(int(cx), int(row_world)),
                    execute_offset_ticks=0,
                    next_decision_ticks=5,
                    metadata=metadata,
                ))
            elif sel >= 5 and sel < 5 + len(own_ab_rows) and card_mask[sel]:
                row = own_ab_rows[sel - 5]
                u_rec = self.ab_uses.setdefault(row['source_entity'], [0, -1])
                u_rec[0] += 1
                u_rec[1] = tick
                actions.append(ActionV1(
                    owner=p,
                    kind=ActionKind.ACTIVATE_ABILITY,
                    source_entity=row['source_entity'],
                    card_id=row['source_card_id'],
                    ability_id=row['ability_id'],
                    execute_offset_ticks=0,
                    next_decision_ticks=5,
                ))
            else:
                actions.append(ActionV1(owner=p, kind=ActionKind.WAIT, next_decision_ticks=5))

        ms = (time.monotonic() - t0) * 1000.0
        return SimpleNamespace(
            inference_ms=ms,
            value=value,
            decoded=SimpleNamespace(actions=actions),
        )
