from hero_registry import HEROES, VALIDATED_CARDS


def test_batch_candidates_bind_to_pinned_single_charge_spell_and_unit_tables():
    from cr_ai.env import tables

    nodes=tables._read_gz_json('card_logic.json.gz')['nodes']
    candidates=[spec for cid,spec in HEROES.items() if cid not in VALIDATED_CARDS and not spec.require_membership]
    for spec in candidates:
        spell=nodes[f'SPELL_HERO.{spec.form_spell}']['effective_record']
        assert (spell.get('SummonCharactersList') or [spell['SummonCharacter']])==[spec.source]
        unit=nodes[f'EXT.{spec.source}']['effective_record']
        assert unit['Ability']==spec.ability_id
        assert nodes[f'ABILITY.{spec.ability_id}']['effective_record']['MaxCharges']==spec.max_charges==1
        assert tables.resolve_entity_card_form(spec.source,spec.card_id)==(spec.name,'hero',True)
        gid=2166136261
        for byte in ('Character'+spec.source).encode('utf-8'):
            gid=((gid^byte)*16777619)&0xffffffff
        assert gid==spec.source_gid
