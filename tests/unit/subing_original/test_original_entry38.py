from fractions import Fraction as F

from scripts.research.subing_original_entry38 import enumerate_breaks, segment_intersection


def test_independent_intersection_preserves_direction_and_height_sign():
    assert segment_intersection({'dif': -2, 'dea': -1}, {'dif': 1, 'dea': 0}) == ('LONG', F(-1, 2), F(1, 2))
    assert segment_intersection({'dif': 3, 'dea': 1}, {'dif': 0, 'dea': 2}) == ('SHORT', F(3, 2), F(1, 2))
    assert segment_intersection({'dif': 2, 'dea': 1}, {'dif': 3, 'dea': 1}) is None


def test_direct_sse_keeps_ties_and_disallows_singleton_class():
    values = tuple(map(F, (1, 1, 2, 3, 3)))
    assert enumerate_breaks(values) == ((F(3, 2), F(5, 2)), F(2, 3))
    assert enumerate_breaks(tuple(map(F, (1, 1, 9)))) == ((), None)
