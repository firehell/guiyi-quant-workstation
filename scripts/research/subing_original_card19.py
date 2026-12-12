"""Reproduce the first-camp 023 I2401 teaching card from the original local video."""

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from scripts.research.subing_original_batch6 import encoded, publish
from scripts.research.subing_original_chain_check import read


ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / 'output/subing-original-evidence-19/course-index'
OUTPUT = ROOT / 'output/subing-original-evidence-19/card'
VIDEO = (ROOT.parent / '期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）'
         / '023.专项训练1 交易测评表 .mp4')
VIDEO_SHA256 = '42f29fe8a1b78501fd52abfe89f6fc1636d90a361a0687e4b551c8e5d34e55a8'
FRAME_SHA256 = {
    186: '3267c4d73b72aad308b5988f1a900bc229b6c11f0e430fd4352d686316222244',
    211: 'f1f51feefeb3c4b17a6ecd25e1a2c01df06eda1ea1ce8f0f302706a44b6dea15',
    230: '24edc249869794d16c4f13740bd3ee56c3677707ca1c62739ed2419f61aa00f1',
    447: 'a84a4d210a9e29f716daeaf47da4b74608a98b8d7208ace1bbdd84de89898825',
    860: '44e174c7d440d0e103453b2e507967b89562046ed138df1ca4ebf391370f4061',
    1030: 'bf89df310c8fc89bfd085ee9b142b2632c45731924870ea7e4e0f50cfdefe8c3',
    1050: '06c6a76658ac0e66ba102fa03b1084ddbef9aad38cb30857f589fea9d97de531',
}
INDEX_SHA256 = {
    0: 'cbf9e5815b64d6d60b0424364b5820733f288acc78d6ca4023d566ae21334dfe',
    300: '3600e6d798eb3777702e768ab591c2b9be76701edf9d9d58a5eee26dc8fa7c4d',
    600: 'c81a4eb8cf2bff0c73afdea31eb017d17a05e05632b5b3c04ae8d4d3a6eddc7f',
    900: '9aee030bfeaf9569429975da01ebb7f16e4a53b98b87eeadb7622316fc718ec3',
    1200: 'd27412f1d2ead7a27f666d1fb5f4ce5a168d65816565c662aa8ec6015f8c5aa3',
}
D = Decimal
TZ = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class Cursor:
    video_second: int
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    ma21: Decimal

    def project(self):
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high or self.volume < 1:
            raise ValueError('CARD19_INVALID_SCREEN_OHLCV')
        return {'frame_second': self.video_second, 'bar_start_beijing': self.start.isoformat(),
                'bar_end_beijing': (self.start + timedelta(minutes=5)).isoformat(),
                'open': str(self.open), 'high': str(self.high), 'low': str(self.low), 'close': str(self.close),
                'volume': self.volume, 'displayed_ma21': str(self.ma21), 'close_minus_displayed_ma21': str(self.close-self.ma21)}


# Manually read from the left cursor panel and top-left MA on exact frames.
CURSORS = (
    Cursor(186, datetime(2023, 11, 15, 11, 20, tzinfo=TZ), D('987.5'), D('990.0'), D('987.5'), D('989.0'), 6657, D('986.57')),
    Cursor(211, datetime(2023, 11, 15, 10, 5, tzinfo=TZ), D('987.5'), D('988.0'), D('984.0'), D('984.0'), 3301, D('989.76')),
)
SCREEN_MA = {'5m': D('956.45'), '15m': D('958.02'), '30m': D('960.74'), '60m': D('965.95'),
             '120m': D('961.31'), '1d': D('922.36')}
LAST_QUOTE = D('958.5')
SHORT_STOP_NOTE = D('995')


def _index():
    rows = []
    for start, pin in INDEX_SHA256.items():
        raw = json.loads(read(INDEX / f'023-{start}.json', pin), parse_float=Decimal)
        if (raw['source'], raw['video'], raw['start']) != (VIDEO_SHA256, VIDEO.name, start):
            raise ValueError('CARD19_AUDIO_INDEX_IDENTITY')
        rows.extend((start + item['start'], start + item['end'], item['text']) for item in raw['segments'])
    return rows


def _window(rows, start, end, keywords):
    matches = [line for a, b, line in rows if start <= a < b <= end and '请不吝点赞' not in line]
    if not all(word in ''.join(matches) for word in keywords):
        raise ValueError('CARD19_AUDIO_WINDOW_DRIFT')
    return {'clip_seconds': [start, end], 'source_type': 'PINNED_ASR_INDEX_NOT_WORD_FOR_WORD_AUDIO_CERTIFICATION'}


def _frame(second):
    raw = subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-ss', str(second), '-i', str(VIDEO),
                          '-map', '0:v:0', '-frames:v', '1', '-f', 'image2pipe', '-c:v', 'png', '-'],
                         check=True, capture_output=True).stdout
    if sha256(raw).hexdigest() != FRAME_SHA256[second]:
        raise ValueError('CARD19_IMAGE_DRIFT')
    return raw


def _images(*, extract=False):
    with VIDEO.open('rb') as stream:
        from hashlib import file_digest

        if file_digest(stream, 'sha256').hexdigest() != VIDEO_SHA256:
            raise ValueError('CARD19_VIDEO_IDENTITY')
    result = {}
    for second, pin in FRAME_SHA256.items():
        filename = f'023-{second}.png'
        path = OUTPUT / 'screens' / filename
        if extract:
            _store(path, _frame(second))
        read(path, pin)
        result[str(second)] = {'path': f'screens/{filename}', 'sha256': pin}
    return result


def _negative():
    contrast = {freq: str(LAST_QUOTE - moving_average) for freq, moving_average in SCREEN_MA.items()}
    below = [freq for freq, distance in contrast.items() if D(distance) < 0]
    if (below != ['30m', '60m', '120m'] or D(contrast['5m']) <= 0
            or not D('0.57') > D('0.19') or SHORT_STOP_NOTE <= LAST_QUOTE):
        raise ValueError('CARD19_FRAME_READOUT_CONTRADICTION')
    rows = (
        ('均线之下做空', 'NO', 'SCREEN_CORROBORATES_5M_DISPLAYED_QUOTE_ABOVE_MA21'),
        ('MACD 死叉', 'NO', 'SCREEN_CORROBORATES_5M_DISPLAYED_DIF_ABOVE_DEA'),
        ('DIFF 与 DEA 在 0 轴附近形成死叉', 'NO', 'NO_CURRENT_DEATH_CROSS; NO_INDEPENDENT_NEARNESS_MEASUREMENT'),
        ('成交量放大', 'NO', 'TEACHER_MARK; EXACT_VOLUME_COMPARISON_BASELINE_UNPROVEN'),
        ('多周期共振向下', 'NO', 'SCREEN_BELOW_AVERAGE_IN_ONLY_30M_60M_120M; NO_ALIGNED_CLOSE_CLOCKS'),
        ('开仓后死叉延续', 'NOT_APPLICABLE', 'AFTER_ACTUAL_ENTRY_ONLY; TEACHER_SAYS_NO_ENTRY'),
        ('均线斜率为负', 'NO', 'TEACHER_MARK; NUMERIC_SLOPE_RULE_AND_RANGE_UNPROVEN'),
        ('下破前期低点', 'NO', 'TEACHER_MARK; SELECTED_LOW_AND_FIRST_KNOWN_CLOCK_UNPROVEN'),
        ('止损点（均线、上一 K 线高点）', 'HYPOTHETICAL_NOTE_ONLY', 'PRIOR_HIGH_995_WRITTEN; NO_ORDER_OR_SIZE'),
    )
    return {'contract': 'I2401', 'source_frames': [860, 1030], 'model_action': None, 'teacher_entry_review': 'DO_NOT_OPEN',
            'table_status_counts': {status: sum(row[1] == status for row in rows) for status in ('NO', 'NOT_APPLICABLE', 'HYPOTHETICAL_NOTE_ONLY')},
            'table': [{'item': item, 'card_state': state, 'evidence': authority} for item, state, authority in rows],
            'screen_readouts': {'shared_quote': str(LAST_QUOTE), 'displayed_ma21': {f: str(v) for f, v in SCREEN_MA.items()},
                'shared_quote_minus_displayed_ma21': contrast, 'below_displayed_ma21': below,
                'displayed_5m_dif': '0.57', 'displayed_5m_dea': '0.19', 'displayed_5m_histogram': '0.76',
                'displayed_5m_volume': 6313, 'time_scope': 'DISPLAY_ONLY; NO_COMMON_COMPLETED_ENDPOINT_ESTABLISHED'},
            'hypothetical_stop': {'price': str(SHORT_STOP_NOTE), 'difference_from_displayed_quote_points': str(SHORT_STOP_NOTE - LAST_QUOTE),
                'basis': 'PRIOR_HIGH_IN_TEACHING_NOTE', 'basis_confirmed_at': None, 'planned_entry': None, 'entry_fill': None,
                'stop_order': None, 'approved_risk_budget': None, 'position_quantity': None, 'per_lot_loss': None}}


def replay(*, extract=False):
    rows = _index()
    frames = _images(extract=extract)
    clips = {
        'hypothetical_short': _window(rows, 997, 1038, ('没开仓', '如果你开了仓')),
        'initial_buffer_example': _window(rows, 1045, 1072, ('一两个点或者三四个点', '弹上去')),
        'short_line_long_exit_example': _window(rows, 180, 217, ('止损点', '最低点', '一定要走')),
        'far_intersection_sizing_example': _window(rows, 221, 238, ('七手', '两手')),
        'discipline_direction_first': _window(rows, 447, 466, ('不能做哪一个方向', '等就行了')),
    }
    by_market_time = sorted(CURSORS, key=lambda item: item.start)
    return {'policy': 'subing_original_card19_teaching_comparison_v1', 'source': {'video': VIDEO.name,
        'video_sha256': VIDEO_SHA256, 'code_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
        'index_sha256': {f'023-{s}.json': v for s, v in INDEX_SHA256.items()}, 'frames': frames, 'clips': clips},
        'I2401_short_counterexample': _negative(),
        'I2401_5m_historical_cursors': {'record_order': 'SORTED_BY_CHART_TIME; VIDEO_REVIEW_MOVES_BACKWARD',
            'rows': [row.project() for row in by_market_time], 'broker_fill_or_entry_time': None,
            'example_only': 'THE TWO CURSORS ARE NOT AN ENTRY_EXIT_PAIR'},
        'long_table_scope': {'source_frame': 447, 'initial_stop_candidates': ['MA', 'PREVIOUS_CANDLE_LOW'],
            'ma_trailing_take_profit_is_distinct': True, 'post_entry_golden_cross_persistence': 'AFTER_ENTRY_ONLY'},
        'exit_and_position_size': {'lesson_candidates': {'long_stop_below_ma': 'MA_MINUS_CHOSEN_QUOTE_POINTS',
            'oral_buffer_examples_points': [1, 2, 3, 4], 'universal_number': None, 'point_is_not_a_proVEN_exchange_tick': True,
            'prior_candle_extreme_candidate': {'long': 'LOW', 'short': 'HIGH'},
            'known_intrabar_or_close_trigger': None, 'known_buffer_selection': None},
            'oral_pricing_examples': {'currency_or_size_unproven': True, 'recent_long_quote_points': ['990', '980'],
                'recent_long_adverse_points': str(D('990')-D('980')), 'older_long_entry_about': '800'},
            'oral_far_cross_size_examples': [{'original_lots': 10, 'example_lots': 7, 'ratio': '0.7'},
                                            {'original_lots': 5, 'example_lots': 2, 'ratio': '0.4'}],
            'symbolic_loss_per_lot_before_costs': 'abs(entry_reference - protective_price) * contract_multiplier',
            'symbolic_quantity_ceiling_before_other_limits': 'floor(approved_trade_loss_budget / (loss_per_lot_before_costs + estimated_cost_per_lot))',
            'computed_executable_lots': None},
        'assessment': {'method': 'YES_NO_NOTE_CARD_WITH_POST_ENTRY_CONDITION', 'teacher_numeric_score': None,
            'ledger_consistency_score': None, 'account_halt_or_resume_rules': None, 'R5_new_score': False,
            'R6_new_score': False, 'review_is_teaching_only': True}}


def _store(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError('CARD19_EXISTING_ARTIFACT_DRIFT')
    else:
        publish(path, raw)


def main():
    result = replay(extract=True)
    raw = encoded(result)
    path = OUTPUT / 'report.json'
    _store(path, raw)
    print(f'{sha256(raw).hexdigest()}  {path}')


if __name__ == '__main__':
    main()
