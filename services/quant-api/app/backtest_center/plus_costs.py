"""Audited, offline execution terms for supported native backtest windows."""

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re

from .codec import digest
from . import ec_transition
from .errors import BacktestError
from .historical_plus_costs import (
    COMBINED_COST_INDEX_SHA256, COMBINED_COST_PROFILE, COST_PROFILE as HISTORICAL_COST_PROFILE,
    HistoricalCostSlice, read_cost_slice,
)
from .native_products import GUIDED_INTRADAY_PERIODS, GUIDED_PRODUCTS

COST_PROFILE = "shfe_fu2603_rqdata_dated_terms_v1"
RESEARCH_PROFILE = "newow_trend_fu_5m_rqalpha_plus_dated_costs_trial_v2"
CONTRACT = "FU2603"
MINIMUM_SIZE_PRODUCTS = frozenset({"ao", "bz", "ec", "lc", "pl", "pr", "ps", "px", "sh"})
MINIMUM_SIZE_EXECUTION_POLICY = "dated_minimum_open_size_physical_next_same_session_1m_v1"
SOURCE = "rqdatac.futures.get_trading_parameters"
CZCE_NO_PUBLISHED_DAILY_LIMIT = "czce_clear_and_reference_trade_limit_v1"
_SHA256 = re.compile(r"[a-f0-9]{64}")
ROWS_SHA256 = "b7c8a54d7c586198e39e8eaa736fbe82ba6ace3d2874891172a3490d04f5beb9"
ADJACENT_ROWS_SHA256 = "8d32e0a4ef24ce2c17840e8718c000c434fb14fbb7e69f0c8354776c50056c56"
ADJACENT_COST_PROFILE = "shfe_fu2603_fu2604_rqdata_dated_terms_v2"
REVIEWED_COSTS = {
    "LH2303": ("lh2303-2023-2026-timeline", "ad9bd366ddecc57b84b85b080eb174ed4072eda6690dc6dfe3f9760fcd404608",
               "dce_lh2303_2023_2026_dated_terms_v1"),
    "LH2305": ("lh2305-2023-2026-timeline", "1aaa56a89223cae885b628c93504905eebb8c9376b644c3a0260bdb1dd46f9cb",
               "dce_lh2305_2023_2026_dated_terms_v1"),
    "LH2307": ("lh2307-2023-2026-timeline", "26d3353748acbdb0a245ef5ed7718bc68c9eff18fb50bfecd36b7c916f2b3fbf",
               "dce_lh2307_2023_2026_dated_terms_v1"),
    "LH2309": ("lh2309-2023-2026-timeline", "77acce1a034d1a2451fcdac02d301da45a74c65ad8066d4e45477925a7fb2e30",
               "dce_lh2309_2023_2026_dated_terms_v1"),
    "LH2311": ("lh2311-2023-2026-timeline", "12fa9fa8a96420afcf327f0c175cf8507f6aff701a14f4a84a4d0e98854e4c62",
               "dce_lh2311_2023_2026_dated_terms_v1"),
    "LH2401": ("lh2401-2023-2026-timeline", "a0c2654af65130c0d6a3ed0ab0a47f2355d33c049474332336297a7f03204d5d",
               "dce_lh2401_2023_2026_dated_terms_v1"),
    "LH2403": ("lh2403-2023-2026-timeline", "71c65fd255704af8749712af0f765c278ad7f0145415d16a3aafd376ad8b414c",
               "dce_lh2403_2023_2026_dated_terms_v1"),
    "LH2405": ("lh2405-2023-2026-timeline", "e85138847ccb1ed76bc4d351f3631aee9f5ab779c26627903f13901083992254",
               "dce_lh2405_2023_2026_dated_terms_v1"),
    "LH2409": ("lh2409-2023-2026-timeline", "788c9bb6d4f1ada573c68e8ecfd9e2774597a9b6c1c7d8263b2d20dfc089a7db",
               "dce_lh2409_2023_2026_dated_terms_v1"),
    "LH2411": ("lh2411-2023-2026-timeline", "d294fcd61d12747f86ce4afdce977704b51400606126acc8dc4b840693ad8452",
               "dce_lh2411_2023_2026_dated_terms_v1"),
    "LH2501": ("lh2501-2023-2026-timeline", "a26906b4b366eee00be3e57ca75a658965b0dab5016d5aaea8c4737a491501cb",
               "dce_lh2501_2023_2026_dated_terms_v1"),
    "LH2503": ("lh2503-2023-2026-timeline", "ef7898db5f8074277436e7a3c0a1f1c23d32340f89b0e5489e236b5446502184",
               "dce_lh2503_2023_2026_dated_terms_v1"),
    "LH2505": ("lh2505-2023-2026-timeline", "3cd4e4481fdfb6760bf0ec92f4273628d765d002404480c22d4cfb7a382d6481",
               "dce_lh2505_2023_2026_dated_terms_v1"),
    "LH2509": ("lh2509-2023-2026-timeline", "bf6ab4dccf5a23de56b901a6c4fca72f4907c9f55b73dd03d47d18c74b38ffde",
               "dce_lh2509_2023_2026_dated_terms_v1"),
    "LH2511": ("lh2511-2023-2026-timeline", "0ddf36ba3ac1db3725f0bc72362de84c9ae770ccd31d95518c588f528563ffc6",
               "dce_lh2511_2023_2026_dated_terms_v1"),
    "LH2601": ("lh2601-2023-2026-timeline", "19421f25b77564cc4ff422517a92757239a04d4d875f326e61325cfa646f466d",
               "dce_lh2601_2023_2026_dated_terms_v1"),
    "LH2603": ("lh2603-2023-2026-timeline", "5d253cd478097dc0d06aa79ca0da38147e6839a9b07974d9fef26be47c8bf378",
               "dce_lh2603_2023_2026_dated_terms_v1"),
    "LH2605": ("lh2605-2023-2026-timeline", "f5e9d0916437b3d448f1664b3d44e1c19935ae5c1fb2fe044022eafeb29c0540",
               "dce_lh2605_2023_2026_dated_terms_v1"),
    "LH2607": ("lh2607-2023-2026-timeline", "669cd3113d5e03406111a9a77ef9b6dca0305258ba7f99a2736d07900629bafb",
               "dce_lh2607_2023_2026_dated_terms_v1"),
    "LH2609": ("lh2609-2023-2026-timeline", "06190d2e4d629aca607f5d47f3d34c2f84f3163fab1483265cce4a69ef3df57e",
               "dce_lh2609_2023_2026_dated_terms_v1"),
    "LH2611": ("lh2611-2023-2026-timeline", "70721c45f739894d9bbf8a37e49dfe2f6d86aa036f965f8bff207baa1116e181",
               "dce_lh2611_2023_2026_dated_terms_v1"),
    "LH2701": ("lh2701-2023-2026-timeline", "6741bcda5a50d5c465ff87d7129a62f0413628f697ad126495d93784d44857a0",
               "dce_lh2701_2023_2026_dated_terms_v1"),
    "LH2703": ("lh2703-2023-2026-timeline", "b2ad07214e33c9978b8cea50a6b6e51db052937a2ae913de80bb96280f8ac8c7",
               "dce_lh2703_2023_2026_dated_terms_v1"),
    "JM2505": ("jm2505-2023-2026-timeline", "ecf0d05c4537b547d9681f1d42796a4e8ab92e00adc893efdaa75dd9d0ccc655",
               "dce_jm2505_2023_2026_dated_terms_v1"),
    "JM2509": ("jm2509-2023-2026-timeline", "3fbfc285b6ab72563e7388f3b6e7e50a77ba011a85ed342af90352bc303ef21b",
               "dce_jm2509_2023_2026_dated_terms_v1"),
    "JM2601": ("jm2601-2023-2026-timeline", "9d1c5f3d8062abfcc1b0686dc640372c6ef3720a7a8fb55f7d79b81ccac214da",
               "dce_jm2601_2023_2026_dated_terms_v1"),
    "JM2605": ("jm2605-2023-2026-timeline", "425436a199adecec0d8eaa12bf7adebd8b1c3d9db1de1ebeab5a94d4046e0421",
               "dce_jm2605_2023_2026_dated_terms_v1"),
    "FU2701": ("fu2701-20261023-20261202", "23bee0ca85465f707e12484c0190556ef823a780c7bb9ef7a14e6fab8bfef2ac",
               "shfe_fu2701_20261023_20261202_dated_terms_v2"),
    **dict.fromkeys(("RB2701", "RB2705", "HC2701", "HC2705"), (
        "rb-hc-20261030-20261202", "6db5b8549fa3eb179a9e27680f12bfc708f9831635fabda5371d7ea3b0996a46",
        "shfe_rb_hc_20261030_20261202_dated_terms_v1",
    )),
    **dict.fromkeys(("BU2701", "RU2701"), (
        "bu-ru-20261030-20261202", "0cc6254cc2b06054cbb5bbd45926f926d4dcb33270a9e0868f47e00cd0340587",
        "shfe_bu_ru_20261030_20261202_dated_terms_v1",
    )),
    **dict.fromkeys(("AL2701", "ZN2701", "CU2701"), (
        "al-zn-cu-20261030-20261202", "40e22309d01c749df5d1ae7a6e0ba55043a138de2ba7848088abcd0d9b54f5e9",
        "shfe_al_zn_cu_20261030_20261202_dated_terms_v1",
    )),
    "AL2612": ("al2612-20261023-20261113", "7855bcd846baeaf0ed0c5a8947030882f1b65e2e6d40012de29b2465e7c4596f",
               "shfe_al2612_20261023_20261113_dated_terms_v1"),
    **dict.fromkeys(("NI2701", "SN2701"), (
        "ni-sn-20261030-20261202", "d593cf9ae4194b974ca8c173b1c0ff7dcc893831b69d67b12ee0ce7760403877",
        "shfe_ni_sn_20261030_20261202_dated_terms_v1",
    )),
    **dict.fromkeys(("NI2612", "ZN2612"), (
        "ni-zn2612-20261023-20261113", "b74ff5d451327c8ba0534be0ce075bb800ddd425de01b0e115f59a00071f76bf",
        "shfe_ni_zn2612_20261023_20261113_dated_terms_v1",
    )),
    **dict.fromkeys(("AU2702", "AG2702"), (
        "au-ag-20261030-20261202", "c2451b8d53a870221cdd68c9037b1435830bb95a2274a7e7bf599eaef50ab6e3",
        "shfe_au_ag_20261030_20261202_dated_terms_v1",
    )),
    "SC2701": ("sc-20261030-20261201", "d67e54386545f16ac401c7063bb4e89bc1b47580ab12a1c8302290570332d836",
               "ine_sc_20261030_20261201_dated_terms_v1"),
    "SC2612": ("sc2612-20261106-20261110", "e16f3576330f276b2f85ec2b3e7a67dba2f53786615ce95699b7f1316cb97966",
               "ine_sc2612_20261106_20261110_dated_terms_v1"),
    "EC2701": ("ec-20261028-20261201", "045611869a195ba9401048f23e4c7ca662203d7cca53fcf9c23c8ae66a4ae490",
               "ine_ec_20261028_20261201_dated_terms_v1"),
    "C2701": ("c2701-20261102-20261201", "2663abbf1e2c5d6ceb8ab06b1f76495f14904a296a5ed4597307eb85d1e07afa",
              "dce_c2701_20261102_20261201_dated_terms_v1"),
    "I2701": ("i2701-20261102-20261201", "a4020cae4b428b8cdc9d5e88c96f3f57ca3932a695fd21746b75b960a99204b2",
              "dce_i2701_20261102_20261201_dated_terms_v1"),
    "J2701": ("j2701-20261102-20261201", "fa2d496f60ee317cbd28fc5f5895eea0a90d4ee8cb8bb87bab5d8f0b63e67f1c",
              "dce_j2701_20261102_20261201_dated_terms_v1"),
    "JM2701": ("jm2701-20261102-20261201", "a7c11d2e68b8f6daaeded17794aec233cc6893720c5108f3838ec828ad3f8329",
               "dce_jm2701_20261102_20261201_dated_terms_v1"),
    "M2701": ("m2701-20261102-20261201", "4b7848d5f11d299b378bd58299a302584f40a5721e783e4c9efb7e010d68a0d7",
              "dce_m2701_20261102_20261201_dated_terms_v1"),
    "P2701": ("p2701-20261102-20261201", "dd4d10c02cff87621cea719a02a45aa5745a6d3293820924147c045c77804a23",
              "dce_p2701_20261102_20261201_dated_terms_v1"),
    "Y2701": ("y2701-20261102-20261201", "a425018643c8fefab3b307dfe4f6994a15db1425bf3e90bb46cc546a4584c94f",
              "dce_y2701_20261102_20261201_dated_terms_v1"),
    "B2312": ("b2312-20231011-20231117", "22388c8db834e08424a536d761746170ed29da6b63c599d41c436c2c56c5f51d",
              "dce_b2312_20231011_20231117_dated_terms_v1"),
    "L2701": ("l2701-20261102-20261201", "8401d9f13e39a14fccfc511c07ed9d4376e018948f95fa23708c833d1213655d",
              "dce_l2701_20261102_20261201_dated_terms_v1"),
    "PP2701": ("pp2701-20261102-20261201", "4fbeae3df50f1e59ab8ae812a9e4ceb152c95ff397cc0f439c3977ef255d2e76",
               "dce_pp2701_20261102_20261201_dated_terms_v1"),
    "V2701": ("v2701-20261102-20261201", "9880e1a8c8f3e31e79cfdf8a71f38da5425d87bf9acddb3c44cfe048cfa00b58",
              "dce_v2701_20261102_20261201_dated_terms_v1"),
    "PG2701": ("pg2701-20261102-20261201", "6c0962a35c7a2426d9a30e4a4ff471947eb090104eaa28afb3a05d7a4e04de3d",
               "dce_pg2701_20261102_20261201_dated_terms_v1"),
    "CF2701": ("cf2701-20261102-20261201", "ee3839630965d15b576352c5c58f6b6d22ae4fb6a6100e7ed3d87d8364b6881a",
               "czce_cf2701_20261102_20261201_dated_terms_v1"),
    "FG2701": ("fg2701-20261102-20261201", "92226838210bf153915b59139e0c707dd781cc8719fc1c0ecf6f36e14110613f",
               "czce_fg2701_20261102_20261201_dated_terms_v1"),
    "MA2701": ("ma2701-20261102-20261201", "8df6ca9f98d16686844707a3dc44a76166a67364e56ea48787e19c2a666020a6",
               "czce_ma2701_20261102_20261201_dated_terms_v1"),
    "TA2701": ("ta2701-20261102-20261201", "3297665efeaab9b125fe26cca8f4e3964bee64fd6f799db2b1a8d1b7c9b24f6a",
               "czce_ta2701_20261102_20261201_dated_terms_v1"),
    "OI2701": ("oi2701-20261102-20261201", "30c485b28f4b05f16f2080b08360bdf15b956d3cfade94c7db11ec945078e6ad",
               "czce_oi2701_20261102_20261201_dated_terms_v1"),
    "RM2701": ("rm2701-20261102-20261201", "96bf6679ebd3fd423f8269268bff761b2c048c83984fd85f5ce38c9a35a33889",
               "czce_rm2701_20261102_20261201_dated_terms_v1"),
    "SA2701": ("sa2701-20261102-20261201", "68ee8e7c0477841cb1086f6473c882fa48d35ebe4adbb0a163ac0e024e8f3092",
               "czce_sa2701_20261102_20261201_dated_terms_v1"),
    "SM2701": ("sm2701-20261028-20261201", "65e46151195ec5a7dbb04a72f9a3fd011e4260ecb39630e1c111c4d18bf5ef54",
               "czce_sm2701_20261028_20261201_dated_terms_v1"),
    "SR2701": ("sr2701-20261102-20261201", "1aab55f40fd47206170814e56a6b5ccb34d86e941348d0bd98b732ffe25bec5a",
               "czce_sr2701_20261102_20261201_dated_terms_v1"),
    "SH2601": ("sh2601-20251013-20251111", "baa7bdbcfce6e98a7a57f9d35a1c411630fe179a7be081b60b4b73cee64c940b",
               "czce_sh2601_20251013_20251111_dated_terms_v1"),
    "AP2701": ("ap2701-20261016-20261123", "4dd163806943f84d386aacfbf708327a3d9d214e45990fd486334066a773b67b",
               "czce_ap2701_20261016_20261123_dated_terms_v1"),
    "PF2701": ("pf2701-20261016-20261201", "48f6bcf7b08190a813201b3261a8a8e61b7797fe9e5bfe61a9597a45473d6918",
               "czce_pf2701_20261016_20261201_dated_terms_v1"),
    "PK2703": ("pk2703-20261016-20261201", "6054115b12f1489052515d3e57eba30ec089b3650dc6d204e331d8f739657a18",
               "czce_pk2703_20261016_20261201_dated_terms_v1"),
    "PL2701": ("pl2701-20261016-20261201", "328eb9ca6171a2e6c5e2dc0bf6e6c31ff704b679b640715ed44d49f568508997",
               "czce_pl2701_20261016_20261201_dated_terms_v1"),
    "PR2701": ("pr2701-20261016-20261201", "511b0af23d64d9e5c1debdb671870d48e772738860abbfc3df22f4f58e027840",
               "czce_pr2701_20261016_20261201_dated_terms_v1"),
    "PX2701": ("px2701-20261016-20261201", "ba58c1c4f9fb3f90f332ed89d2ab08d027e22d0ba3be63b130dacb8997b3ad82",
               "czce_px2701_20261016_20261201_dated_terms_v1"),
    "SF2701": ("sf2701-20261016-20261201", "1ef4ea36cb0831ad1afce0a8b91232cfe2b170652e6c7a16cbc8b3efed2f715b",
               "czce_sf2701_20261016_20261201_dated_terms_v1"),
    "CJ2409": ("cj2409-20240619-20240725", "2fe80792e05241db782b5dc63fff1dfed5999a01f8ca94de2be9e5dde16df4fd",
               "czce_cj2409_20240619_20240725_dated_terms_v1"),
    "UR2409": ("ur2409-20240701-20240814", "8ae58eee062910e8e4bf96b6eee43814037f7b08850e7acc1fce69fa05a15968",
               "czce_ur2409_20240701_20240814_dated_terms_v1"),
    "SI2612": ("si2612-20261023-20261103", "cfbdb4d2eb7e12d0b7603a0d7d9400d0f8e56d2c5ff547442cc48ccfae5c273c",
               "gfex_si2612_20261023_20261103_dated_terms_v2"),
    "SI2701": ("si2701-20261028-20261201", "778b42e35171a527e56c3db59d8b607031585cfff0a687abe81481027b2a5346",
               "gfex_si2701_20261028_20261201_dated_terms_v1"),
    "LC2605": ("lc2605-20251121-20251225", "9aa51ef0f9d7b2900d883834566e748a81ddc5e435ca5a2852d00fe4e245b21f",
               "gfex_lc2605_20251121_20251225_dated_terms_v1"),
    "PS2601": ("ps2601-20251106-20251210", "00dc6d5297eafe89f71399606cc4aa0883d3015dc0c7faa428ce1dd5bf6ceb6f",
               "gfex_ps2601_20251106_20251210_dated_terms_v1"),
    "PG2612": ("pg2612-20261023-20261119", "eec867653b1e4299e4855445f18be6cf73cf7e3cd20804d90baf19740d3e4872",
               "dce_pg2612_20261023_20261119_dated_terms_v2"),
    **dict.fromkeys(("AO2701", "PB2701", "SS2701"), (
        "ao-pb-ss-20261030-20261202", "c14d79660ed4bf5c0630b5daea5e6ef9aa4c7853ee4f57aa623cb72a1c384842",
        "shfe_ao_pb_ss_20261030_20261202_dated_terms_v1",
    )),
}
POINT_IN_TIME_EVIDENCE = (
    "https://www.shfe.com.cn/publicnotice/notice/202405/t20240529_801782.html",
    "https://www.shfe.com.cn/publicnotice/notice/202512/t20251205_829720.html",
    "https://www.shfe.com.cn/regulation/exchangerules/historicalversion/202508/t20250807_828542.html",
    "https://www.shfe.com.cn/publicnotice/notice/202511/t20251128_829643.html",
    "https://www.shfe.com.cn/services/calenderandholidays/holiday/",
)
ADJACENT_EFFECTIVE_EVIDENCE = (
    "https://www.shfe.com.cn/regulation/exchangerules/productrules/202512/t20251231_829966.html",
    "https://www.shfe.com.cn/publicnotice/notice/202602/t20260203_830354.html",
    "https://www.shfe.com.cn/publicnotice/notice/202602/t20260209_830421.html",
)
MAX_PROFILE_BYTES = 64 * 1024
# SHFE applies the 10th-trading-day requirement at the preceding settlement.
# These boundaries apply to the audited FU2603 window, including clipped Runs.
MARGIN_CHANGES_AT_SETTLEMENT = {date(2026, 1, 15): date(2026, 1, 16)}
HOLIDAY_SETTLEMENT = {
    date(2026, 2, 12): date(2026, 2, 13),
    date(2026, 2, 24): date(2026, 2, 25),
}
ADJACENT_SETTLEMENT = {
    "FU2603": {**MARGIN_CHANGES_AT_SETTLEMENT, **HOLIDAY_SETTLEMENT, date(2026, 2, 5): date(2026, 2, 6)},
    "FU2604": HOLIDAY_SETTLEMENT,
}


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_PROFILE_BYTES + 1)
    if len(data) > MAX_PROFILE_BYTES:
        raise BacktestError("PLUS_COST_PROFILE_TOO_LARGE")
    return data


def uses_minimum_size(product: str, strategy: str, frequency: str) -> bool:
    return (product in MINIMUM_SIZE_PRODUCTS and strategy in {"newow_trend", "newow_oscillation"}
            and frequency in {"15m", "30m", "60m"})


def reviewed_cost_path(contract: str) -> Path | None:
    if terms := REVIEWED_COSTS.get(contract):
        exchange = GUIDED_PRODUCTS[contract[:-4].lower()].exchange.lower()
        return Path(__file__).with_name("inputs") / f"{exchange}-{terms[0]}.json"
    return None


def _one_lot_admitted(row: dict, market_order: dict | None, contract: str, day: date) -> bool:
    exchange_min = row.get("exchange_market_order_min_quantity")
    exchange_max = row.get("exchange_market_order_max_quantity")
    if exchange_min is not None or exchange_max is not None:
        if (
            not market_order or market_order["order_type"] != "MarketOrder" or contract not in market_order["contracts"]
            or not date.fromisoformat(market_order["effective_trading_date"]) <= day
            <= date.fromisoformat(market_order["valid_through_sample_trading_date"])
            or (exchange_min, exchange_max) != (market_order["minimum_per_order"], market_order["maximum_per_order"])
        ):
            return False
    minima = tuple(Decimal(str(value)) for value in (row["min_order_quantity"], exchange_min) if value is not None)
    maxima = tuple(Decimal(str(value)) for value in (row["max_order_quantity"], exchange_max) if value is not None)
    return bool(minima and maxima and all(value.is_finite() and 0 < value <= 1 for value in minima)
                and all(value.is_finite() and value >= 1 for value in maxima))


def _minimum_order_bounds(row: dict, market_order: dict, contract: str, day: date) -> tuple[int, int, int]:
    if (market_order.get("order_type") != "MarketOrder" or contract not in market_order["contracts"]
            or not date.fromisoformat(market_order["effective_trading_date"]) <= day
            <= date.fromisoformat(market_order["valid_through_sample_trading_date"])):
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")

    def lots(raw) -> int:
        value = Decimal(str(raw))
        if not value.is_finite() or value <= 0 or value != value.to_integral_value():
            raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
        return int(value)

    min_market = lots(market_order["minimum_per_order"])
    lower = max(lots(row["min_order_quantity"]), min_market)
    upper = lots(market_order["maximum_per_order"])
    if (not min_market <= lower <= upper
            or row.get("exchange_market_order_min_quantity") not in (None, market_order["minimum_per_order"])
            or row.get("exchange_market_order_max_quantity") not in (None, market_order["maximum_per_order"])):
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    return lower, min_market, upper


def _verify_order_budgets(
    contract: str, dated_rows: dict[date, dict], market_order: dict, reporting: dict,
    signal_frequency: str | None, *, czce_daily_limit_evidence: dict | None = None,
    minimum_market_bounds: dict[date, tuple[int, int, int]] | None = None,
) -> None:
    from .plus_inputs import session_windows

    session_minutes = tuple(
        ((closing.hour - opening.hour) * 60 + closing.minute - opening.minute) % (24 * 60)
        for opening, closing in session_windows(contract)
    )
    continuous_minutes = sum(session_minutes)
    max_open_lots = continuous_minutes
    if signal_frequency in GUIDED_INTRADAY_PERIODS:
        period = int(signal_frequency[:-1])
        # At most one buy for each completed signal bucket, including the short
        # tail. Intraday orders stay in their signal Session and are not retried.
        # A forced rollover submission can only close the old contract.
        max_open_lots = sum((minutes + period - 1) // period for minutes in session_minutes)
    published_limit = market_order["separate_daily_opening_limit"]
    if isinstance(published_limit, dict):
        published_limit = published_limit[contract]
    if published_limit is None:
        _verify_czce_no_published_limit(contract, dated_rows, czce_daily_limit_evidence)
    else:
        daily_limit = Decimal(str(published_limit))
        for day, row in dated_rows.items():
            dated_limit = Decimal(row["max_order_quantity"])
            size = minimum_market_bounds[day][0] if minimum_market_bounds else 1
            if any(not limit.is_finite() or limit < max_open_lots * size for limit in (daily_limit, dated_limit)):
                raise BacktestError("PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT")

    # The reporting bound also covers forced closes and cancellation attempts.
    max_messages = 3 * continuous_minutes
    first = date.fromisoformat(reporting["effective_from_trading_date"])
    last = date.fromisoformat(reporting["valid_through_sample_trading_date"])
    if (
        not 0 < continuous_minutes <= reporting["modeled_max_native_minutes"]
        or max_messages > min(reporting["max_modeled_messages_per_contract_per_day"], reporting["zero_fee_max_daily_messages"])
        or Decimal(reporting["zero_fee_cny_per_message"]) != 0
        or any(not first <= day <= last for day in dated_rows)
    ):
        raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")


def _verify_czce_no_published_limit(contract: str, dated_rows: dict[date, dict], evidence: dict | None) -> None:
    # This evidence is shipped only in a pinned reviewed cost package. Empty
    # provider values alone do not establish the exchange's rule.
    if (
        not evidence or evidence.get("source") != CZCE_NO_PUBLISHED_DAILY_LIMIT
        or evidence.get("physical_contract") != contract
    ):
        raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
    witnesses = evidence.get("trading_days", {})
    for day, row in dated_rows.items():
        proof = witnesses.get(day.isoformat(), {})
        if (
            row["max_order_quantity"] is not None
            or proof.get("exchange_contract") != contract[:-4] + contract[-3:]
            or proof.get("clearing_limit") != "" or proof.get("reference_limit") != ""
            or not all(_SHA256.fullmatch(str(proof.get(key))) for key in ("clearing_sha256", "reference_sha256"))
        ):
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")


@dataclass(frozen=True, slots=True)
class DatedCosts:
    path: Path
    artifact_sha256: str
    rows_sha256: str
    rows: dict[date, dict]
    margin_at_settlement: dict[date, dict]
    contract: str
    profile_id: str
    evidence: tuple[str, ...]
    effective_at_settlement: dict[date, date]
    source: str = SOURCE
    intraday_reference_dates: dict[date, date] | None = None
    historical_costs: HistoricalCostSlice | None = None
    order_terms_sha256: str | None = None
    order_policy: str | None = None
    order_policy_evidence_sha256: str | None = None
    quantity_limits: dict[date, tuple[int, int, int]] | None = None
    minimum_market_bounds: dict[date, tuple[int, int, int]] | None = None

    def order_quantity_admitted(self, day: date, quantity: int, *, opening: bool, opened_today: int) -> bool:
        """Check one physical order and the gross, two-sided daily opening total."""
        if type(quantity) is not int or type(opened_today) is not int or opened_today < 0:
            return False
        bounds = (self.quantity_limits or {}).get(day)
        if bounds is None:
            return False
        minimum, maximum, daily_open_limit = bounds
        return minimum <= quantity <= maximum and (not opening or opened_today + quantity <= daily_open_limit)

    @classmethod
    def read_historical_costs(cls, index: Path, contract: str, days) -> "DatedCosts":
        """Read exact money inputs independently of the order admission check."""
        historical = read_cost_slice(index, contract, tuple(days))
        settlement = {}
        effective = {}
        cost_keys = (
            "long_margin_ratio", "short_margin_ratio", "open_commission", "close_commission",
            "close_commission_today", "commission_type",
        )
        try:
            rows = {day: {key: row[key] for key in cost_keys} for day, row in historical.rows.items()}
            for day, archived in historical.rows.items():
                row = rows[day]
                margins = archived["settlement_margin"]
                for key in ("long_margin_ratio", "short_margin_ratio"):
                    margin = Decimal(margins[key])
                    if not margin.is_finite() or margin <= 0:
                        raise ValueError()
                    if margin != Decimal(row[key]):
                        change = archived["settlement_changes"][key]
                        successor = date.fromisoformat(change["successor"])
                        if change["phase"] != "preceding_close_settlement" or successor <= day:
                            raise ValueError()
                        if effective.setdefault(day, successor) != successor:
                            raise ValueError()
                if (row["commission_type"] not in {"by_volume", "by_money"}
                        or any(not Decimal(row[key]).is_finite() or Decimal(row[key]) <= 0 for key in cost_keys[:2])
                        or any(not Decimal(row[key]).is_finite() or Decimal(row[key]) < 0 for key in cost_keys[2:5])):
                    raise ValueError()
                settlement[day] = margins
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED") from None
        rows_hash = digest({
            "index": historical.index_sha256,
            "member": historical.member_sha256,
            "rows": [historical.rows[day] for day in sorted(historical.rows)],
        })
        profile = COMBINED_COST_PROFILE if historical.index_sha256 == COMBINED_COST_INDEX_SHA256 else HISTORICAL_COST_PROFILE
        return cls(
            historical.member, historical.member_sha256, rows_hash, rows, settlement, contract,
            profile, (historical.index_sha256,), effective, historical_costs=historical,
        )

    @classmethod
    def load(
        cls, path: Path | None, contract: str, days, *, signal_frequency: str | None = None,
        minimum_order_size: bool = False,
    ) -> "DatedCosts":
        required = tuple(days)
        historical = cls.read_historical_costs(path, contract, required) if path and path.name == "index.json" else None
        if historical and contract == ec_transition.CONTRACT and set(required) <= ec_transition.ORDER_DAYS:
            ec_transition.check_limit_order_terms(required, historical.historical_costs.rows,
                                                  historical.margin_at_settlement, signal_frequency)
            return replace(
                historical, rows_sha256=digest({"dated_costs": historical.rows_sha256, "policy": ec_transition.POLICY,
                                               "order_sources": ec_transition.ORDER_EVIDENCE_SHA256}),
                evidence=historical.evidence + ec_transition.EXECUTION_EVIDENCE,
                order_policy=ec_transition.POLICY, order_policy_evidence_sha256=ec_transition.ORDER_EVIDENCE_SHA256,
            )
        reviewed = REVIEWED_COSTS.get(contract)
        if historical and (not reviewed or GUIDED_PRODUCTS[contract[:-4].lower()].exchange not in {"DCE", "CZCE", "GFEX"}):
            raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
        if reviewed:
            path = reviewed_cost_path(contract)
        if path is None or not path.is_absolute() or (contract not in ADJACENT_SETTLEMENT and not reviewed):
            raise BacktestError("PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE")
        try:
            path = path.resolve(strict=True)
            if not path.is_file():
                raise BacktestError("PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE")
            data = _read(path)
            artifact_sha256 = sha256(data).hexdigest()
            raw = json.loads(data)
            rows = raw["rows"]
            rows_sha256 = digest(rows)
            if raw["source"] != SOURCE:
                raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
            market_order = None
            reporting = None
            czce_daily_limit_evidence = None
            if reviewed:
                _, expected, profile = reviewed
                if artifact_sha256 != expected:
                    raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
                exchange = GUIDED_PRODUCTS[contract[:-4].lower()].exchange.lower()
                sources = raw["evidence"]
                if exchange in {"dce", "czce", "gfex"}:
                    reporting = sources[f"{exchange}_order_report_fee"]
                    fee_basis = sources[f"{exchange}_trade_fee_basis"]
                    evidence = (
                        fee_basis.get("exchange_notice_republication") or fee_basis["exchange_rule_or_corroboration"],
                        reporting.get("exchange_document_copy") or reporting["exchange_notice_republication"],
                    )
                else:
                    evidence = tuple(sources[f"{exchange}_monthly_{name}"] for name in ("article", "sheet"))
                    shfe_reporting = sources.get("shfe_order_report_fee")
                    # Older reviewed profiles store only a reporting citation and an upper bound.
                    if exchange == "shfe" and shfe_reporting and "effective_from_trading_date" in shfe_reporting:
                        reporting = shfe_reporting
                        evidence += (reporting["notice"],)
                if market_order := sources.get(f"{exchange}_market_order_quantity"):
                    evidence += (market_order["official_notice"],)
                if exchange == "czce":
                    czce_daily_limit_evidence = sources.get("czce_daily_opening_limit")
                effective = {date.fromisoformat(day): date.fromisoformat(successor)
                             for day, successor in raw["effective_at_settlement"].get(contract, {}).items()}
            elif rows_sha256 == ADJACENT_ROWS_SHA256:
                profile, evidence = ADJACENT_COST_PROFILE, POINT_IN_TIME_EVIDENCE + ADJACENT_EFFECTIVE_EVIDENCE
                effective = ADJACENT_SETTLEMENT[contract]
            elif rows_sha256 == ROWS_SHA256:
                if contract != CONTRACT:
                    raise BacktestError("PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE")
                profile, evidence, effective = COST_PROFILE, POINT_IN_TIME_EVIDENCE, MARGIN_CHANGES_AT_SETTLEMENT
            else:
                raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
            by_day = {date.fromisoformat(row["trading_date"]): row for row in rows if row["contract"] == contract}
            if not required or any(
                day not in by_day or effective.get(day, day) not in by_day for day in required
            ):
                raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED" if historical
                                    else "PLUS_COST_PROFILE_COVERAGE_MISSING")
            if reviewed and not minimum_order_size and any(
                not _one_lot_admitted(by_day[day], market_order, contract, day) for day in required
            ):
                raise BacktestError("PLUS_ONE_LOT_NOT_ADMITTED")
            requested_rows = {day: by_day[day] for day in required}
            minimum_market_bounds = None
            if minimum_order_size:
                if not reviewed or market_order is None:
                    raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
                minimum_market_bounds = {
                    day: _minimum_order_bounds(row, market_order, contract, day) for day, row in requested_rows.items()
                }
                # Older reviewed packages cover the existing one-lot execution only.
                if reporting is None and any(bounds[0] != 1 for bounds in minimum_market_bounds.values()):
                    raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
            quantity_limits = None
            if contract.startswith("JM") and market_order and "daily_opening_limit_evidence" in market_order:
                quantity_limits = {}
                for day, row in requested_rows.items():
                    day_key = day.isoformat()
                    phases = [phase for phase in market_order["daily_opening_limit_evidence"]
                              if phase["effective"] <= phase["start"] <= day_key <= phase["end"]]
                    if len(phases) != 1 or not phases[0]["notice"]:
                        raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
                    lower = max(Decimal(row["min_order_quantity"]), Decimal(row["exchange_market_order_min_quantity"]))
                    upper = min(Decimal(row["max_order_quantity"]), Decimal(row["exchange_market_order_max_quantity"]))
                    cap = min(Decimal(phases[0]["separate_limit"]), Decimal(row["max_order_quantity"]))
                    if not (0 < lower <= upper and cap > 0 and all(v == int(v) for v in (lower, upper, cap))):
                        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
                    quantity_limits[day] = (int(lower), int(upper), int(cap))
            if (historical or reporting is not None) and (market_order is None or reporting is None):
                raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
            if reporting is not None:
                _verify_order_budgets(
                    contract, requested_rows, market_order, reporting, signal_frequency,
                    czce_daily_limit_evidence=czce_daily_limit_evidence,
                    minimum_market_bounds=minimum_market_bounds,
                )
        except BacktestError:
            raise
        except (OSError, TypeError, ValueError, KeyError, InvalidOperation):
            raise BacktestError("PLUS_COST_PROFILE_UNREADABLE") from None
        settlement = {day: by_day[effective.get(day, day)] for day in required}
        if historical:
            for day in required:
                recorded = historical.rows[day]
                if (
                    recorded["commission_type"] != requested_rows[day]["commission_type"]
                    or any(Decimal(recorded[key]) != Decimal(requested_rows[day][key])
                           for key in recorded if key != "commission_type")
                    or any(Decimal(value) != Decimal(settlement[day][key])
                           for key, value in historical.margin_at_settlement[day].items())
                ):
                    raise BacktestError("PLUS_HISTORICAL_COST_CONFLICT")
            return replace(
                historical, path=path, order_terms_sha256=artifact_sha256,
                quantity_limits=quantity_limits, minimum_market_bounds=minimum_market_bounds,
                rows_sha256=digest({"dated_costs": historical.rows_sha256, "order_terms": artifact_sha256}),
                evidence=historical.evidence + evidence,
            )
        return cls(
            path, artifact_sha256, rows_sha256, requested_rows, settlement,
            contract, profile, evidence, {day: successor for day, successor in effective.items() if day in required},
            quantity_limits=quantity_limits, minimum_market_bounds=minimum_market_bounds,
        )

    def settlement_long_margin(self, day: date) -> Decimal:
        return Decimal(self.margin_at_settlement[day]["long_margin_ratio"])

    def snapshot(self) -> dict:
        snapshot = {"cost_profile_id": self.profile_id, "cost_source": self.source, "cost_rows_sha256": self.rows_sha256,
                "cost_artifact_sha256": self.artifact_sha256, "cost_effective_evidence": self.evidence,
                "margin_change_at_preceding_settlement": {
                    day.isoformat(): effective.isoformat() for day, effective in self.effective_at_settlement.items()
                }}
        if self.intraday_reference_dates is not None:
            snapshot["intraday_cost_reference_dates"] = {
                day.isoformat(): previous.isoformat() for day, previous in self.intraday_reference_dates.items()
            }
        if self.historical_costs is not None:
            snapshot["historical_cost_index_sha256"] = self.historical_costs.index_sha256
            if self.order_terms_sha256 is not None:
                snapshot["historical_order_terms_sha256"] = self.order_terms_sha256
        if self.minimum_market_bounds is not None:
            snapshot["order_size_policy"] = MINIMUM_SIZE_EXECUTION_POLICY
        if self.order_policy is not None:
            snapshot.update(order_policy=self.order_policy,
                            order_policy_evidence_sha256=self.order_policy_evidence_sha256,
                            limit_order_trading_days=[day.isoformat() for day in self.rows])
        return snapshot

    def verify_unchanged(self) -> None:
        if self.historical_costs is not None:
            self.historical_costs.verify_unchanged()
            if self.order_terms_sha256 is None:
                return
        try:
            unchanged = sha256(_read(self.path)).hexdigest() == (self.order_terms_sha256 or self.artifact_sha256)
        except (OSError, BacktestError):
            unchanged = False
        if not unchanged:
            raise BacktestError("PLUS_COST_PROFILE_CHANGED_DURING_RUN")


class DatedCostDataSource:
    """Let Plus's native data proxy, fee and margin engines consume exact dated terms."""

    def __init__(self, native, costs: DatedCosts):
        from rqalpha.const import COMMISSION_TYPE
        from rqalpha.data.base_data_source.storages import FuturesTradingParameters

        self._native = native
        self._settling = None
        self._contract = costs.contract
        self._effective = costs.effective_at_settlement
        self._settlement_terms = costs.margin_at_settlement
        self._parameters = {
            day: FuturesTradingParameters(
                close_commission_ratio=float(row["close_commission"]),
                close_commission_today_ratio=float(row["close_commission_today"]),
                commission_type=COMMISSION_TYPE[row["commission_type"].upper()],
                open_commission_ratio=float(row["open_commission"]),
                long_margin_ratio=float(row["long_margin_ratio"]),
                short_margin_ratio=float(row["short_margin_ratio"]),
            )
            for day, row in costs.rows.items()
        }

    def begin_settlement(self, day: date, instrument) -> None:
        self._settling = day
        if day in self._effective:
            instrument.get_long_margin_ratio.cache_clear()
            instrument.get_short_margin_ratio.cache_clear()

    def get_futures_trading_parameters(self, instrument, dt):
        day = dt.date() if isinstance(dt, datetime) else dt
        if instrument.order_book_id != self._contract or day not in self._parameters:
            raise BacktestError("PLUS_COST_PROFILE_COVERAGE_MISSING")
        parameters = self._parameters[day]
        if day == self._settling:
            margins = self._settlement_terms[day]
            return parameters._replace(long_margin_ratio=float(margins["long_margin_ratio"]),
                                       short_margin_ratio=float(margins["short_margin_ratio"]))
        return parameters

    def __getattr__(self, name):
        return getattr(self._native, name)
