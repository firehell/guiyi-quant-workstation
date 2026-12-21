import pytest

from scripts.research import subing_original_short39 as study


def _predictions(*, missing_near=False):
    return {
        key: {'actual': {'prediction': 'DO_NOT_OPEN'}, 'equal': {'prediction': 'DO_NOT_OPEN'},
              **({} if key == 'V03' and missing_near else {'near': {'prediction': 'ABSTAIN'}})}
        for key in study.KEYS
    }


def test_only_the_locked_section_is_parsed_and_action_status_stays_exact():
    text = f'14:30减1手\n{study.HEADER}{study.SEAL[:12]}\n[V01] 近零 / 观察 / 放弃\n'
    parsed, excluded_lines = study.parse_answer(text.encode(), study.SEAL)
    result, metrics = study.grade(parsed, _predictions())
    assert excluded_lines == 1
    assert result['V01']['actual']['outcome'] == 'DISAGREE'
    assert result['V01']['equal']['outcome'] == 'AGREE'
    assert result['V01']['near']['outcome'] == 'ABSTAIN'
    assert metrics['near'] == dict(expected=6, eligible=1, agree=0, disagree=0, abstain=1, excluded={'PENDING': 5})


def test_seen_skipped_uncertain_and_missing_evidence_stay_out_of_eligible_counts():
    text = (f'{study.HEADER}{study.SEAL[:12]}\n[V01] 近零 / 开空 / 开空 · 已见\n[V02] 未审\n'
            '[V03] 近零 / 不确定 / 开空\n')
    parsed, _ = study.parse_answer(text.encode(), study.SEAL)
    result, metrics = study.grade(parsed, _predictions(missing_near=True))
    assert result['V01']['actual'] == {'status': 'SEEN'}
    assert result['V02']['actual'] == {'status': 'SKIPPED'}
    assert result['V03']['actual'] == {'status': 'UNCERTAIN'}
    assert result['V03']['near'] == {'status': 'MISSING_EVIDENCE'}
    assert metrics['actual']['eligible'] == 0
    assert metrics['equal']['eligible'] == metrics['equal']['disagree'] == 1


def test_cross_paper_duplicate_out_of_order_and_tampered_header_are_rejected():
    current = study.HEADER + study.SEAL[:12]
    for text in (f'{current}\n[V02] 偏远 / 放弃 / 放弃',
                 f'{current}\n[V01] 偏远 / 放弃 / 放弃\n[V01] 偏远 / 放弃 / 放弃',
                 f'{current}\n[U01] 偏远 / 放弃 / 放弃',
                 current.replace(study.SEAL[:12], '000000000000') + '\n[V01] 偏远 / 放弃 / 放弃'):
        with pytest.raises(ValueError):
            study.parse_answer(text.encode(), study.SEAL)


@pytest.mark.skipif(not study.ANSWER.is_file() or not (study.frozen.OUT / 'private/predictions.json').is_file(),
                    reason='Local original answer or sealed paper unavailable')
def test_pinned_paper_and_actual_intake_score_all_eighteen_fields():
    result = study.report()
    assert result['field_status'] == {'SCORED': 18}
    assert result['separate_non_question_lines'] == 1
    for field in ('actual', 'equal'):
        assert result['metrics'][field] == dict(expected=6, eligible=6, agree=2, disagree=4, abstain=0, excluded={})
    assert result['metrics']['near'] == dict(expected=6, eligible=6, agree=0, disagree=0, abstain=6, excluded={})


@pytest.mark.skipif(not study.ANSWER.is_file(), reason='Local sealed paper unavailable')
def test_public_adjacent_background_is_the_strict_prior_model_input():
    import json
    from decimal import Decimal

    frozen = study.frozen
    page = (frozen.OUT / 'public/review-35.html').read_text()
    cards, _ = json.JSONDecoder().raw_decode(page.split('const cards=', 1)[1])
    scored = study.report()
    _, events = frozen._paper()
    contrasts = {}
    for (key, item), card, event in zip(scored['items'].items(), cards, events, strict=True):
        upper = item['upper']
        name = '日线' if upper['frequency'] == '1d' else '60 分钟'
        shown, = [row for row in card['backgrounds'] if row['name'] == name]
        assert shown['time'] == frozen.ui.time_text({'bar_end': upper['closed_at']})
        assert shown['close'] == f"{Decimal(upper['close']):.2f}"
        assert shown['ema'].split(' → ')[-1] == f"{Decimal(upper['ema21']):.2f}"
        assert frozen.old.DT(upper['confirmed_at']) < frozen.old.DT(item['at'])
        if item['answers']['actual']['outcome'] == 'DISAGREE':
            assert Decimal(upper['close']) > Decimal(upper['ema21'])
            local = event['context'][-1]
            assert Decimal(local['close']) < Decimal(local['ema21']) and Decimal(item['local_ema_delta']) < 0
            contrasts[key] = Decimal(local['close']) - Decimal(upper['ema21'])
    assert contrasts == dict(V02=Decimal('-1.499924'), V03=Decimal('24.183107'),
                             V05=Decimal('-5.830298'), V06=Decimal('-34.715293'))
