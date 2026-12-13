"""Shared action contracts, error types, card-play translation, and card labels."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

BOARD_WIDTH = 18
BOARD_HEIGHT = 32
ACTION_VERSION = 'action.v1'


class UnsupportedFrame(ValueError):
    """Raised when a live observation or action falls outside the supported runtime contract."""


class ContractError(ValueError):
    """Raised when an action contract is malformed."""


class ActionKind(str, Enum):
    WAIT = 'wait'
    WAIT_UNTIL_AFFORDABLE = 'wait_until_affordable'
    PLAY_CARD = 'play_card'
    ACTIVATE_ABILITY = 'activate_ability'


class TargetKind(str, Enum):
    NONE = 'none'
    GRID = 'grid'
    FRIENDLY_ENTITY = 'friendly_entity'
    ENEMY_ENTITY = 'enemy_entity'
    DIRECTION = 'direction'
    AREA_CENTER = 'area_center'


def _jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in sorted(value.items(), key=lambda p: str(p[0]))}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class ActionV1:
    owner: int
    kind: ActionKind
    hand_slot: int | None = None
    card_id: int | None = None
    source_entity: int | None = None
    ability_id: str | None = None
    target_kind: TargetKind = TargetKind.NONE
    target_grid: tuple[int, int] | None = None
    target_entity: int | None = None
    subcell_offset: tuple[float, float] | None = None
    execute_offset_ticks: int = 0
    next_decision_ticks: int = 1
    requested_at_ms: int | None = None
    generated_at_ms: int | None = None
    action_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    version: str = field(default=ACTION_VERSION, init=False)

    def __post_init__(self) -> None:
        kind = self.kind if isinstance(self.kind, ActionKind) else ActionKind(str(self.kind))
        target_kind = self.target_kind if isinstance(self.target_kind, TargetKind) else TargetKind(str(self.target_kind))
        object.__setattr__(self, 'kind', kind)
        object.__setattr__(self, 'target_kind', target_kind)
        if self.owner not in (0, 1):
            raise ContractError('action owner must be 0 or 1')
        if self.execute_offset_ticks < 0:
            raise ContractError('execute_offset_ticks must be non-negative')
        if self.next_decision_ticks < 1:
            raise ContractError('next_decision_ticks must be positive')
        if self.hand_slot is not None and not 0 <= self.hand_slot < 4:
            raise ContractError('hand_slot must be in 0..3')
        if self.card_id is not None and self.card_id <= 0:
            raise ContractError('card_id must be positive')
        if self.source_entity is not None and self.source_entity < 0:
            raise ContractError('source_entity must be non-negative')
        if self.target_entity is not None and self.target_entity < 0:
            raise ContractError('target_entity must be non-negative')
        grid = None if self.target_grid is None else (int(self.target_grid[0]), int(self.target_grid[1]))
        offset = None if self.subcell_offset is None else (float(self.subcell_offset[0]), float(self.subcell_offset[1]))
        object.__setattr__(self, 'target_grid', grid)
        object.__setattr__(self, 'subcell_offset', offset)
        if grid is not None and not (0 <= grid[0] < BOARD_WIDTH and 0 <= grid[1] < BOARD_HEIGHT):
            raise ContractError(f'target_grid must be inside {BOARD_WIDTH}x{BOARD_HEIGHT}')
        if target_kind in (TargetKind.GRID, TargetKind.DIRECTION, TargetKind.AREA_CENTER) and grid is None:
            raise ContractError(f'{target_kind.value} actions require target_grid')
        if target_kind in (TargetKind.FRIENDLY_ENTITY, TargetKind.ENEMY_ENTITY) and self.target_entity is None:
            raise ContractError(f'{target_kind.value} actions require target_entity')
        if target_kind == TargetKind.NONE and (grid is not None or self.target_entity is not None):
            raise ContractError('target_kind=none cannot carry a target')
        if kind == ActionKind.PLAY_CARD and self.hand_slot is None:
            raise ContractError('play_card requires hand_slot')
        if kind == ActionKind.WAIT_UNTIL_AFFORDABLE and self.hand_slot is None:
            raise ContractError('wait_until_affordable requires hand_slot')
        if kind == ActionKind.ACTIVATE_ABILITY and self.source_entity is None:
            raise ContractError('activate_ability requires source_entity')
        if kind == ActionKind.WAIT and any(
            item is not None for item in (self.hand_slot, self.card_id, self.source_entity, self.ability_id)
        ):
            raise ContractError('wait actions cannot carry a source')
        if not isinstance(self.metadata, MappingProxyType):
            object.__setattr__(self, 'metadata', MappingProxyType(dict(self.metadata)))

    def to_dict(self) -> dict[str, Any]:
        return {item.name: _jsonable(getattr(self, item.name)) for item in fields(self)}


def play_request(action: ActionV1, observed_tick: int) -> dict[str, int] | None:
    """Return a card request; scheduling is the host's responsibility."""
    if action.kind in (ActionKind.WAIT, ActionKind.WAIT_UNTIL_AFFORDABLE):
        return None
    if action.kind != ActionKind.PLAY_CARD:
        raise UnsupportedFrame('Skills require a separate ability request')
    if action.hand_slot is None or action.target_grid is None:
        raise UnsupportedFrame('a card play needs a hand slot and grid target')
    x, y = action.target_grid
    ox, oy = action.subcell_offset or (0.0, 0.0)
    return {
        'slot': int(action.hand_slot),
        'x': round((x + 0.5 + ox) * 1000),
        'y': round((y + 0.5 + oy) * 1000),
        'tick': int(observed_tick),
    }


CARD_NAMES: dict[int, tuple[str, str]] = {
    26000000: ('骑士', 'Knight'),
    26000001: ('弓箭手', 'Archers'),
    26000002: ('哥布林', 'Goblins'),
    26000003: ('巨人', 'Giant'),
    26000004: ('皮卡超人', 'P.E.K.K.A'),
    26000005: ('亡灵', 'Minions'),
    26000006: ('气球兵', 'Balloon'),
    26000007: ('女巫', 'Witch'),
    26000008: ('野蛮人', 'Barbarians'),
    26000009: ('戈仑石人', 'Golem'),
    26000010: ('骷髅兵', 'Skeletons'),
    26000011: ('瓦基丽武神', 'Valkyrie'),
    26000012: ('骷髅军团', 'Skeleton Army'),
    26000013: ('炸弹兵', 'Bomber'),
    26000014: ('火枪手', 'Musketeer'),
    26000015: ('飞龙宝宝', 'Baby Dragon'),
    26000016: ('王子', 'Prince'),
    26000017: ('法师', 'Wizard'),
    26000018: ('迷你皮卡', 'Mini P.E.K.K.A'),
    26000019: ('哥布林投矛手', 'Spear Goblins'),
    26000020: ('骷髅巨人', 'Giant Skeleton'),
    26000021: ('野猪骑士', 'Hog Rider'),
    26000022: ('亡灵大军', 'Minion Horde'),
    26000023: ('寒冰法师', 'Ice Wizard'),
    26000024: ('皇家巨人', 'Royal Giant'),
    26000025: ('骷髅守卫', 'Guards'),
    26000026: ('公主', 'Princess'),
    26000027: ('黑暗王子', 'Dark Prince'),
    26000028: ('三个火枪手', 'Three Musketeers'),
    26000029: ('熔岩猎犬', 'Lava Hound'),
    26000030: ('冰雪精灵', 'Ice Spirit'),
    26000031: ('烈焰精灵', 'Fire Spirit'),
    26000032: ('掘地矿工', 'Miner'),
    26000033: ('电磁炮', 'Sparky'),
    26000034: ('巨石投手', 'Bowler'),
    26000035: ('狂暴樵夫', 'Lumberjack'),
    26000036: ('野蛮人攻城槌', 'Battle Ram'),
    26000037: ('地狱飞龙', 'Inferno Dragon'),
    26000038: ('戈仑冰人', 'Ice Golem'),
    26000039: ('重甲亡灵', 'Mega Minion'),
    26000040: ('吹箭哥布林', 'Dart Goblin'),
    26000041: ('哥布林团伙', 'Goblin Gang'),
    26000042: ('闪电法师', 'Electro Wizard'),
    26000043: ('野蛮人精锐', 'Elite Barbarians'),
    26000044: ('猎人', 'Hunter'),
    26000045: ('飞斧屠夫', 'Executioner'),
    26000046: ('幻影刺客', 'Bandit'),
    26000047: ('皇家卫队', 'Royal Recruits'),
    26000048: ('暗夜女巫', 'Night Witch'),
    26000049: ('蝙蝠', 'Bats'),
    26000050: ('皇家幽灵', 'Royal Ghost'),
    26000051: ('蛮羊骑士', 'Ram Rider'),
    26000052: ('电击车小队', 'Zappies'),
    26000053: ('绿林团伙', 'Rascals'),
    26000054: ('加农炮战车', 'Cannon Cart'),
    26000055: ('超级骑士', 'Mega Knight'),
    26000056: ('骷髅气球', 'Skeleton Barrel'),
    26000057: ('飞行器', 'Flying Machine'),
    26000058: ('攻城炸弹人', 'Wall Breakers'),
    26000059: ('皇家野猪', 'Royal Hogs'),
    26000060: ('哥布林巨人', 'Goblin Giant'),
    26000061: ('渔夫', 'Fisherman'),
    26000062: ('神箭游侠', 'Magic Archer'),
    26000063: ('雷电飞龙', 'Electro Dragon'),
    26000064: ('烟花炮手', 'Firecracker'),
    26000065: ('威猛矿工', 'Mighty Miner'),
    26000067: ('圣水戈仑', 'Elixir Golem'),
    26000068: ('战斗天使', 'Battle Healer'),
    26000069: ('骷髅帝王', 'Skeleton King'),
    26000072: ('弓箭女皇', 'Archer Queen'),
    26000074: ('黄金圣骑', 'Golden Knight'),
    26000077: ('盖世武僧', 'Monk'),
    26000080: ('骷髅飞龙', 'Skeleton Dragons'),
    26000083: ('女巫婆婆', 'Mother Witch'),
    26000084: ('雷电精灵', 'Electro Spirit'),
    26000085: ('雷电巨人', 'Electro Giant'),
    26000087: ('凤凰', 'Phoenix'),
    26000093: ('小王子', 'Little Prince'),
    26000095: ('哥布林爆破手', 'Goblin Demolisher'),
    26000096: ('哥布林机甲', 'Goblin Machine'),
    26000097: ('可疑草丛', 'Suspicious Bush'),
    26000099: ('科学怪哥布林', 'Goblinstein'),
    26000101: ('符文巨人', 'Rune Giant'),
    26000102: ('狂战士', 'Berserker'),
    26000103: ('刺客头领', 'Boss Bandit'),
    26000106: ('浪人', 'Ronin'),
    27000000: ('加农炮', 'Cannon'),
    27000001: ('哥布林小屋', 'Goblin Hut'),
    27000002: ('迫击炮', 'Mortar'),
    27000003: ('地狱之塔', 'Inferno Tower'),
    27000004: ('炸弹塔', 'Bomb Tower'),
    27000005: ('野蛮人小屋', 'Barbarian Hut'),
    27000006: ('特斯拉电磁塔', 'Tesla'),
    27000007: ('圣水收集器', 'Elixir Collector'),
    27000008: ('十字连弩', 'X-Bow'),
    27000009: ('骷髅墓碑', 'Tombstone'),
    27000010: ('烈焰熔炉', 'Furnace'),
    27000012: ('哥布林牢笼', 'Goblin Cage'),
    27000013: ('哥布林钻机', 'Goblin Drill'),
    28000000: ('火球', 'Fireball'),
    28000001: ('万箭齐发', 'Arrows'),
    28000002: ('狂暴法术', 'Rage'),
    28000003: ('火箭', 'Rocket'),
    28000004: ('哥布林飞桶', 'Goblin Barrel'),
    28000005: ('冰冻法术', 'Freeze'),
    28000006: ('镜像法术', 'Mirror'),
    28000007: ('雷电法术', 'Lightning'),
    28000008: ('电击法术', 'Zap'),
    28000009: ('伤害药水法术', 'Poison'),
    28000010: ('骷髅召唤', 'Graveyard'),
    28000011: ('滚木', 'The Log'),
    28000012: ('飓风法术', 'Tornado'),
    28000013: ('克隆法术', 'Clone'),
    28000014: ('地震法术', 'Earthquake'),
    28000015: ('野蛮人滚桶', 'Barbarian Barrel'),
    28000016: ('治疗精灵', 'Heal Spirit'),
    28000017: ('大雪球', 'Giant Snowball'),
    28000018: ('皇家速递', 'Royal Delivery'),
    28000023: ('虚空法术', 'Void'),
    28000024: ('哥布林魔咒', 'Goblin Curse'),
    28000025: ('精灵女王', 'Spirit Empress'),
    28000026: ('藤蔓法术', 'Vines'),
}
