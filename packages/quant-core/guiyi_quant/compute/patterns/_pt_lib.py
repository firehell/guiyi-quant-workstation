# SPDX-License-Identifier: GPL-3.0-only
# From tan-yang/pt-lib src/utils.py at 0e6b590240ab1dee2ce8627b27cfaca67942c3ad,
# Copyright pt-lib and stock-pattern contributors. See LICENSE.pt-lib.
# Guiyi modifications (2026-12-04): extracted scalar predicates and the
# channel parallelism test from patterns_extended.py for prefix-only replay.

from typing import Optional


def is_triangle(
    a: float,
    b: float,
    c: float,
    d: float,
    e: float,
    f: float,
    avgBarLength: float,
) -> Optional[str]:
    r"""
          A
         /\        C
        /  \      /\    E
       /    \    /  \  /\
      /      \  /    \/  F
     /        \/      D
    /         B            Symmetric

        A
       /\      C
      /  \    /\    E
     /    \  /  \  /\
    /      \/    \/  F
           B     D         Descending

         A       C     E
        /\      /\    /\
       /  \    /  \  /  \
      /    \  /    \/    F
     /      \/     D
    /        B             Ascending
    """
    is_ac_straight_line = abs(a - c) <= avgBarLength
    is_ce_straight_line = abs(c - e) <= avgBarLength

    if is_ac_straight_line and is_ce_straight_line and b < d < f < e:
        return "Ascending"

    is_bd_straight_line = abs(b - d) <= avgBarLength

    if is_bd_straight_line and a > c > e > f and f >= d:
        return "Descending"

    if a > c > e and b < d < f and e > f:
        return "Symmetric"

    return None


def is_hns(
    a: float,
    b: float,
    c: float,
    d: float,
    e: float,
    f: float,
    avgBarLength: float,
) -> bool:
    r"""
    Head and Shoulders
                C
                /\
        A      /  \      E
        /\    /    \    /\
       /  \  /      \  /  \
      /    \/________\/____\F__Neckline
     /      B         D     \
    /                        \
    """
    shoulder_height_threshold = round(avgBarLength * 0.6, 2)

    return (
        c > max(a, e)
        and max(b, d) < min(a, e)
        and f < e
        and abs(b - d) < avgBarLength
        and abs(c - e) > shoulder_height_threshold
    )


def is_reverse_hns(
    a: float,
    b: float,
    c: float,
    d: float,
    e: float,
    f: float,
    avgBarLength: float,
) -> bool:
    r"""
    Reverse Head and Shoulders
    \
     \                  /
      \   _B_______D___/___
       \  /\      /\  /F   Neckline
        \/  \    /  \/
        A    \  /    E
              \/
              C
    """
    shoulder_height_threshold = round(avgBarLength * 0.6, 2)

    return (
        c < min(a, e)
        and min(b, d) > max(a, e)
        and f > e
        and abs(b - d) < avgBarLength
        and abs(c - e) > shoulder_height_threshold
    )


def is_double_top(
    a: float,
    b: float,
    c: float,
    d: float,
    aVol: int,
    cVol: int,
    avgBarLength: float,
    atr: float,
) -> bool:
    r"""
    Double Top
          A     C
         /\    /\
        /  \  /  \
       /    \/    D
      /      B
     /
    /
    """
    return (
        c - b < atr * 4
        and abs(a - c) <= avgBarLength * 0.5
        and cVol < aVol
        and b < min(a, c)
        and b < d < c
    )


def is_double_bottom(
    a: float,
    b: float,
    c: float,
    d: float,
    aVol: int,
    cVol: int,
    avgBarLength: float,
    atr: float,
) -> bool:
    r"""
    Double Bottom
      \
       \
        \      B
         \    /\    D
          \  /  \  /
           \/    \/
            A     C
    """

    return (
        b - c < atr * 4
        and abs(a - c) <= avgBarLength * 0.5
        and cVol < aVol
        and b > max(a, c)
        and b > d > c
    )


def channel_slopes_match(upper_slope: float, lower_slope: float) -> bool:
    if upper_slope * lower_slope <= 0:
        return False
    gap_slope = abs(upper_slope - lower_slope)
    avg_slope = (abs(upper_slope) + abs(lower_slope)) / 2
    return gap_slope / avg_slope <= 0.3
