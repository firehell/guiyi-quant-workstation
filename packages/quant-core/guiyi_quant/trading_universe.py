"""Owner-selected trading scope shared by TqKq and the SuBing paper portfolio.

This scope does not change the Market operational subscription universe.
"""

LEGACY_TRADING_SCOPE_VERSION = "shared_sixteen_products_v1"
LEGACY_TRADING_PRODUCTS = tuple("jm lc rb sa fg ma ec v pr ta ur sh sc cj oi i".split())

TRADING_SCOPE_VERSION = "shared_fifteen_products_v2"
TRADING_PRODUCTS = tuple("jm lc rb sa fg ma ec v ta ur sh sc cj oi i".split())
