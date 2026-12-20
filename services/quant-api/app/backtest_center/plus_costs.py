"""Audited, offline execution terms for supported native backtest windows."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING

from .codec import digest
from . import ao_execution, ao_listing, cffex_reporting, ec_reviewed, ec_transition
from .errors import BacktestError
from .historical_plus_costs import (
    CFFEX_COST_INDEX_SHA256, CFFEX_COST_PROFILE,
    CFFEX_HOURLY_TREND_COST_INDEX_SHA256, CFFEX_HOURLY_TREND_COST_PROFILE,
    COMBINED_COST_INDEX_SHA256, COMBINED_COST_PROFILE, COST_PROFILE as HISTORICAL_COST_PROFILE,
    HistoricalCostSlice, INTRADAY_INDEX_SHA256, INTRADAY_PROFILE, read_cost_slice,
)
from .native_products import CFFEX_INDEX_PRODUCTS, GUIDED_INTRADAY_PERIODS, GUIDED_PRODUCTS, index_combination_admitted, registered_product

if TYPE_CHECKING:
    from .plus_inputs import Session

COST_PROFILE = "shfe_fu2603_rqdata_dated_terms_v1"
RESEARCH_PROFILE = "newow_trend_fu_5m_rqalpha_plus_dated_costs_trial_v2"
CONTRACT = "FU2603"
MINIMUM_SIZE_PRODUCTS = frozenset({"ao", "bz", "ec", "lc", "pl", "pr", "ps", "px", "sh"} & GUIDED_PRODUCTS.keys())
MINIMUM_SIZE_EXECUTION_POLICY = "dated_minimum_open_size_physical_next_same_session_1m_v1"
SOURCE = "rqdatac.futures.get_trading_parameters"
CZCE_NO_PUBLISHED_DAILY_LIMIT = "czce_clear_and_reference_trade_limit_v1"
CZCE_DATED_DAILY_LIMIT = "czce_clear_and_reference_trade_limit_v2"
GFEX_DATED_DAILY_LIMIT = "gfex_dated_daily_opening_limits_v1"
PS_SAME_SESSION_OPENING_BUDGET = "gfex_ps_verified_30m_opening_slots_v1"
DCE_INTRADAY_BUDGET = "dce_202611_one_lot_no_separate_cap_listed_v1"
PS_GROSS_OPENING_BUDGET = "gfex_ps_verified_gross_daily_opening_cap_v1"
_SHA256 = re.compile(r"[a-f0-9]{64}")
ROWS_SHA256 = "b7c8a54d7c586198e39e8eaa736fbe82ba6ace3d2874891172a3490d04f5beb9"
ADJACENT_ROWS_SHA256 = "8d32e0a4ef24ce2c17840e8718c000c434fb14fbb7e69f0c8354776c50056c56"
ADJACENT_COST_PROFILE = "shfe_fu2603_fu2604_rqdata_dated_terms_v2"
REVIEWED_MINIMUM_COSTS = {
    "SI2308": ("si2308-post-listing-research-timeline", "2f3db45deeca4a56cf24d3e27001f9d535ae18d44fe8e2f7c1f4681255f95bf7",
               "gfex_si2308_2023_2026_dated_terms_research_warmup_v2"),
    "SI2309": ("si2309-post-listing-research-timeline", "1417c37834246eb5ecc195aed094c603b631733e67d78d8b71542d6b0c35dac0",
               "gfex_si2309_2023_2026_dated_terms_research_warmup_v2"),
    "SI2310": ("si2310-post-listing-research-timeline", "996659eb2337acef92db1e6b3b22d65a1a59a28ff0de3fcaa41765fcf3037110",
               "gfex_si2310_2023_2026_dated_terms_research_warmup_v2"),
    "SI2311": ("si2311-post-listing-research-timeline", "8553224bd267bac065acee08db78da2803e5f01fa274c6588f25ac9b2ced5a80",
               "gfex_si2311_2023_2026_dated_terms_research_warmup_v2"),
    "SI2312": ("si2312-post-listing-research-timeline", "2c5e4d32c108a4aa841ebcae345bef8fb5c29f8caece85d4cf52f50223624ec1",
               "gfex_si2312_2023_2026_dated_terms_research_warmup_v2"),
    "SI2401": ("si2401-post-listing-research-timeline", "bccf3dcc505048e28c361206a3d8e7435dbd92ebcf63c99af53d81df1c7435aa",
               "gfex_si2401_2023_2026_dated_terms_research_warmup_v2"),
    "SI2402": ("si2402-post-listing-research-timeline", "a627253a42f226807b985a43cf6fabc1a88fcf2524a01553aba7882f442195cb",
               "gfex_si2402_2023_2026_dated_terms_research_warmup_v2"),
    "SI2403": ("si2403-post-listing-research-timeline", "8f9d7a8d6ee56e85e5409be3975b2ff86697254d96f24a7129530aa99765b53e",
               "gfex_si2403_2023_2026_dated_terms_research_warmup_v2"),
    "SI2404": ("si2404-post-listing-research-timeline", "0b53096a6e7c176145f3dc79b97876e331d4c09c949828d6e6d2b6e0c17355a1",
               "gfex_si2404_2023_2026_dated_terms_research_warmup_v2"),
    "SI2405": ("si2405-post-listing-research-timeline", "07b5a624efa64354badb8f0dc135e0abd6e158f308c0a5462bbcfc6f2b979854",
               "gfex_si2405_2023_2026_dated_terms_research_warmup_v2"),
    "SI2406": ("si2406-post-listing-research-timeline", "c75907af0891b0ca9b26895e88c00d7e70a79249d58a2e13f4c5c6d2bc71bc2d",
               "gfex_si2406_2023_2026_dated_terms_research_warmup_v2"),
    "SI2407": ("si2407-post-listing-research-timeline", "945faf621f96a685f4d7a2e11419b700564945925ff689180a1682040fd8eeb0",
               "gfex_si2407_2023_2026_dated_terms_research_warmup_v2"),
    "SI2409": ("si2409-post-listing-research-timeline", "32d06c9a0c3c4049b53f8b33b0d0a0c7b8e75b5dd89626e74f48a53bcd574dbc",
               "gfex_si2409_2023_2026_dated_terms_research_warmup_v2"),
    "SI2411": ("si2411-post-listing-research-timeline", "ce97d79b4572a3bfec274f73f7b4a02f7269c44436abe52851ad7e912a2e73af",
               "gfex_si2411_2023_2026_dated_terms_research_warmup_v2"),
    "SI2412": ("si2412-post-listing-research-timeline", "be96b36ea3d1abe5d76fab4fbb22591edb331fa57ec7b66fc47c59ed679f58a4",
               "gfex_si2412_2023_2026_dated_terms_research_warmup_v2"),
    "SI2501": ("si2501-post-listing-research-timeline", "e5dc2caa949278fec76606634b4fac257051b07f33324ab05fad8fd0356d8f9a",
               "gfex_si2501_2023_2026_dated_terms_research_warmup_v2"),
    "SI2502": ("si2502-post-listing-research-timeline", "9685d2477057915634e078ccf74f1a8df5891ceffd3dd36755b1e189f0d1fa37",
               "gfex_si2502_2023_2026_dated_terms_research_warmup_v2"),
    "SI2503": ("si2503-post-listing-research-timeline", "81fb70f00d70c1a1cde32dc7a520feead1b899b07b73602985a1924d9b71fd54",
               "gfex_si2503_2023_2026_dated_terms_research_warmup_v2"),
    "SI2505": ("si2505-post-listing-research-timeline", "37f58a1854ec5a479c4c226948cce448f6eac53164fc344bf1e057a03f9696e4",
               "gfex_si2505_2023_2026_dated_terms_research_warmup_v2"),
    "SI2506": ("si2506-post-listing-research-timeline", "bf084ed33a6633877e65100a0a86d14e4508777f69c42063610bd0ee77a0af44",
               "gfex_si2506_2023_2026_dated_terms_research_warmup_v2"),
    "SI2507": ("si2507-post-listing-research-timeline", "61b10b7cfe2026901476ecb4a9528e8ca26cc2e8ed3519c4231776cdaec30b97",
               "gfex_si2507_2023_2026_dated_terms_research_warmup_v2"),
    "SI2509": ("si2509-post-listing-research-timeline", "2b294028ea8236ed24eaa9ac353bc9995713943793450f37e074a6b3bd00b977",
               "gfex_si2509_2023_2026_dated_terms_research_warmup_v2"),
    "SI2511": ("si2511-post-listing-research-timeline", "78b351c6999458cbd3d90e0984b2835bfa817e26cab0671cb2270b5132bdc9a7",
               "gfex_si2511_2023_2026_dated_terms_research_warmup_v2"),
    "SI2601": ("si2601-post-listing-research-timeline", "8ee6bef68a3ec61249ede401897d3af3672de621e73dd9a659e839508802e4c1",
               "gfex_si2601_2023_2026_dated_terms_research_warmup_v2"),
    "SI2605": ("si2605-post-listing-research-timeline", "75617017cbda06a85588b5d2ffffc35a052a875474fcddbe1307548e5845e568",
               "gfex_si2605_2023_2026_dated_terms_research_warmup_v2"),
    "SI2609": ("si2609-post-listing-research-timeline", "0ba910e0aa0412ad5b3fe9f66e5bfa98df3de3f78197f1e2dc21e70f6b863c4b",
               "gfex_si2609_2023_2026_dated_terms_research_warmup_v2"),
    "SI2611": ("si2611-post-listing-research-timeline", "4a127373dd33f691f8360e165e085ec53ea1b5199e6762a4bad969208194abad",
               "gfex_si2611_2023_2026_dated_terms_research_warmup_v2"),
    "SI2612": ("si2612-post-listing-research-timeline", "6bfdda15a8542e3a474640552425166ce880174d5f83c0cd43d74c109732648a",
               "gfex_si2612_2023_2026_dated_terms_research_warmup_v2"),
    "SI2701": ("si2701-post-listing-research-timeline", "b0cc7981638280214086db03d8c7360f578258c8e613a20271fb2d63ceb04adc",
               "gfex_si2701_2023_2026_dated_terms_research_warmup_v2"),
    "PS2506": ("ps2506-listing-through-20261202", "0aef3986e8b2764ff315f7ae01069c4f733208189808ef989dd57576e67dd134",
               "gfex_ps2506_historical_terms_v2"),
    "PS2507": ("ps2507-listing-through-20261202", "713c338319dc63a1e04b35ef10ceb0e5bb25d0ce531a8f5efcf82f2ee0bf6c6d",
               "gfex_ps2507_historical_terms_v2"),
    "PS2508": ("ps2508-listing-through-20261202", "db2881e5c1110607282b5cd685e4aa27817305bfaece463bbb1a557788a28530",
               "gfex_ps2508_historical_terms_v2"),
    "PS2509": ("ps2509-listing-through-20261202", "bf9998a7645a714d6084e0d1675b5ab983ccd47c2b6a83aed208725d46dc7f5a",
               "gfex_ps2509_historical_terms_v2"),
    "PS2511": ("ps2511-listing-through-20261202", "29389c438db0f1b6aec34c36f48df000ecaa81b62424cc36c88395223c1f1eaf",
               "gfex_ps2511_historical_terms_v2"),
    "PS2601": ("ps2601-listing-through-20261202", "975933c8fa1df57b631f10441cad8b0afb913ece301c8dd6c4b28a8283e817e8",
               "gfex_ps2601_historical_terms_v2"),
    "PS2605": ("ps2605-listing-through-20261202", "7aa3b685a1998a051f5426296f5c4d3f71b8f08264e1ed8aa40353d0b40b296b",
               "gfex_ps2605_historical_terms_v2"),
    "PS2606": ("ps2606-listing-through-20261202", "cc38644829268522064841e9b6d09bf12844c1f8a3b9b468e7f993577b95cc43",
               "gfex_ps2606_historical_terms_v2"),
    "PS2609": ("ps2609-listing-through-20261202", "49910bd5ffce7bae86536ed809d37bf3d5a5eff2121b5f4e0f433769d3c39242",
               "gfex_ps2609_historical_terms_v2"),
    "PS2611": ("ps2611-listing-through-20261202", "e344bfd5688f18d83d44d145aad988e5e8c1f6a152a5cbd0e85076b22e663ace",
               "gfex_ps2611_historical_terms_v2"),
    "PS2612": ("ps2612-listing-through-20261202", "5f394bb1ee7773c1be94489516616a356a5cca733089a2561314fda892ab348b",
               "gfex_ps2612_historical_terms_v2"),
    "PS2701": ("ps2701-listing-through-20261202", "fa2cdc5e817fe6a091a3e291120aa514e7fae0e709a1bc4bc3044bc60bbed5f0",
               "gfex_ps2701_historical_terms_v2"),
    "LC2401": ("lc2401-listing-through-20261202", "7d31ac1542f326c2ea7bb2acc564754c63ab887a472dd31c1517e401cf8c3fb6",
               "gfex_lc2401_historical_terms_v2"),
    "LC2407": ("lc2407-listing-through-20261202", "38f1b3c3f2811d411f9189970571cfc97075b1dba62edcc7f4b2c4d9de9873f5",
               "gfex_lc2407_historical_terms_v2"),
    "LC2411": ("lc2411-listing-through-20261202", "f1a5afb36cf3465e2688a76ce046fdf94bb51daf4ebd7eb1c2a6ceef9cb957c0",
               "gfex_lc2411_historical_terms_v2"),
    "LC2501": ("lc2501-listing-through-20261202", "dde149e83d34e81464d49fe4f6a00b819ca30d4cf6f386b7593e75bc42673486",
               "gfex_lc2501_historical_terms_v2"),
    "LC2505": ("lc2505-listing-through-20261202", "b245eae2ef1abf870daeac60047cabdf7d2f9f7c51959b005f3e1b528f726615",
               "gfex_lc2505_historical_terms_v2"),
    "LC2507": ("lc2507-listing-through-20261202", "d0b09f2dfef902ed970d41080248c9a883e72a446f103bb9a896762c95c4efaa",
               "gfex_lc2507_historical_terms_v2"),
    "LC2509": ("lc2509-listing-through-20261202", "0d9872167b36d27788af77e74b7b752ace65ca74036c3c0fe44bbf8baac7caa8",
               "gfex_lc2509_historical_terms_v2"),
    "LC2511": ("lc2511-listing-through-20261202", "22faaa5ebbe58934f1fd5b91476f918f058e52da1a51cf3e75a86f8862afd659",
               "gfex_lc2511_historical_terms_v2"),
    "LC2601": ("lc2601-listing-through-20261202", "c6a3717cf670227e4c61ca188b905e6936f57d5d5e474c66fa0cdd96096e91c9",
               "gfex_lc2601_historical_terms_v2"),
    "LC2605": ("lc2605-listing-through-20261202", "545e575393568a248a8b0cffacf59ce4621413a9e0a0e752adb2255e5614beca",
               "gfex_lc2605_historical_terms_v2"),
    "LC2609": ("lc2609-listing-through-20261202", "2563cebc39355b38a22a68877e1c66789a587f46e44fb5ecc8a5b135fd49000f",
               "gfex_lc2609_historical_terms_v2"),
    "LC2701": ("lc2701-listing-through-20261202", "a63569e3c17510c2079b09f5669eb801e5a5ceb20703644507b6b1fa1cfbbb76",
               "gfex_lc2701_historical_terms_v2"),
}
REVIEWED_COSTS = {
    "PL2601": ("pl2601-listing-through-20261202", "7736daf6c255aa0eb0318afd8fbe45601c3328dcc1232015eec0ff8b466dd8bb",
               "czce_pl2601_historical_terms_v2"),
    "PL2603": ("pl2603-listing-through-20261202", "6df70d0b2caa1d8cd8bca1d4a259bcc12cad978bedce0889a8ab374d7a35ad53",
               "czce_pl2603_historical_terms_v2"),
    "PL2604": ("pl2604-listing-through-20261202", "387daff205f1fe65367f35ff408ee5056dbc40c87abbbdd1059631380638b7e3",
               "czce_pl2604_historical_terms_v2"),
    "PL2605": ("pl2605-listing-through-20261202", "7f83f290c4a10ea7e297870980a98d29431f9aad94eb4b52f0bfbb0c8e8d51dc",
               "czce_pl2605_historical_terms_v2"),
    "PL2607": ("pl2607-listing-through-20261202", "ffa1d9c7eb3d5ef64b7d3a799b4740b60989ac4f41caf9b52144c54304d4d925",
               "czce_pl2607_historical_terms_v2"),
    "PL2609": ("pl2609-listing-through-20261202", "6f2bef23244c087db6c195e7d220a0c7ecc890c5b82fdc0250246c3a024fa862",
               "czce_pl2609_historical_terms_v2"),
    "PL2611": ("pl2611-listing-through-20261202", "36f5f214b4b4e59869cb316072f4b79c95d3795497d3def22d29b151811b3bd9",
               "czce_pl2611_historical_terms_v2"),
    "PL2612": ("pl2612-listing-through-20261202", "e38bda9fd0f227c6d94f26682913899fd61feb2f39f032d67958cc0af2437535",
               "czce_pl2612_historical_terms_v2"),
    "PL2701": ("pl2701-listing-through-20261202", "45ed59e0b8e6a901caa8ecc79255f7ccc749847973287deaaf85b1dec1cd09cf",
               "czce_pl2701_historical_terms_v2"),
    "PR2503": ("pr2503-listing-through-20261202", "f52425727ada3d7027ae4cc832b90a1f064d2131afb6c446b2ba9923a70d1b6e",
               "czce_pr2503_historical_terms_v2"),
    "PR2505": ("pr2505-listing-through-20261202", "b7de1664a8e98521b6265a9c263c34e8f721b0b70ceb64cb3988f427b42ce28e",
               "czce_pr2505_historical_terms_v2"),
    "PR2506": ("pr2506-listing-through-20261202", "1c48a0e12d43a4a4befbcbed0f5d849cd70fbdaa9e556e8f157ebfff196e417d",
               "czce_pr2506_historical_terms_v2"),
    "PR2507": ("pr2507-listing-through-20261202", "421d302e4b324fccb629c11cb26cab74dcbf8df201a51a6d136bf73e2104974e",
               "czce_pr2507_historical_terms_v2"),
    "PR2509": ("pr2509-listing-through-20261202", "acce6072b94643d8d1f59ba2cd460c81b0295079ba8b8e192e4cca60149a5fb1",
               "czce_pr2509_historical_terms_v2"),
    "PR2510": ("pr2510-listing-through-20261202", "531bc141757f6e41628db06b75a0c15c9a1f323addde46fc5fddcf6d65f7b1ec",
               "czce_pr2510_historical_terms_v2"),
    "PR2511": ("pr2511-listing-through-20261202", "b28224f470c1ad3a5f0913046736f9a845915d550855ef1fe4c0ff2f92d3bcac",
               "czce_pr2511_historical_terms_v2"),
    "PR2512": ("pr2512-listing-through-20261202", "f313cd236d2f893c3eede12a2a050c5c6e9c8ed5cdc867983f36d639bc265fd8",
               "czce_pr2512_historical_terms_v2"),
    "PR2601": ("pr2601-listing-through-20261202", "fdf123286c3fc3ae49112296833a43b85ae8e3feed4cfea3a78bac6dbf152a32",
               "czce_pr2601_historical_terms_v2"),
    "PR2603": ("pr2603-listing-through-20261202", "b37ff5b1e5ba0fc6657519596ccf5b1e4ccf9a2b694d240058039d5d2b28918f",
               "czce_pr2603_historical_terms_v2"),
    "PR2605": ("pr2605-listing-through-20261202", "e23349ac8e77a996711554f72272ad16bc73d09a0f593fa6b95dc1637d833c23",
               "czce_pr2605_historical_terms_v2"),
    "PR2606": ("pr2606-listing-through-20261202", "af7df7f8da2a6a59931bd28b759d17f46908b541a20652c37b90b9c8d34668a7",
               "czce_pr2606_historical_terms_v2"),
    "PR2607": ("pr2607-listing-through-20261202", "a326c406648bca44e5544f555af5262ba91c10a59729095004c81823262794d7",
               "czce_pr2607_historical_terms_v2"),
    "PR2609": ("pr2609-listing-through-20261202", "968d2c39de09955f8e0807c8f6bba16b07bf3acb6563a8c37b59e8e6a22bbf0a",
               "czce_pr2609_historical_terms_v2"),
    "PR2610": ("pr2610-listing-through-20261202", "bd371962b7d4df718df74afb44cab17eb0a67c500749158d3bc5b29faaf1d38a",
               "czce_pr2610_historical_terms_v2"),
    "PR2611": ("pr2611-listing-through-20261202", "687a393e076cfd527605aae98a29453347b8e0d5b157edf1b43d6a56b8596d8a",
               "czce_pr2611_historical_terms_v2"),
    "PR2612": ("pr2612-listing-through-20261202", "f97d5793ece62765d6bd95402f3307d2d29780c94e382e49652517bf5bbbbe99",
               "czce_pr2612_historical_terms_v2"),
    "PR2701": ("pr2701-listing-through-20261202", "bb7e0e3a60565348f3068665572cbafc50ea86dc6a9204120a39906d8dd2600f",
               "czce_pr2701_historical_terms_v2"),
    "PX2405": ("px2405-listing-through-20261202", "3d77f6113af21a53f91c8dc416b83fe3d7deb4160778417a50475f03862d5244",
               "czce_px2405_historical_terms_v2"),
    "PX2409": ("px2409-listing-through-20261202", "40ae673476b9466a3a41ded817b6c88d2d289c254a04b9f4cd09733bb23c362d",
               "czce_px2409_historical_terms_v2"),
    "PX2501": ("px2501-listing-through-20261202", "7d400e1cc164af99812bd83a8658018dca106087c27b0ad7847587b9bb3ac1c7",
               "czce_px2501_historical_terms_v2"),
    "PX2505": ("px2505-listing-through-20261202", "772df9b962097af5c68f40a3e6f1875741ff67367ad05d4fba4958e4c4e619e3",
               "czce_px2505_historical_terms_v2"),
    "PX2509": ("px2509-listing-through-20261202", "71df121b8036e73bfa5b354fb5a29a673b0c5387a98210ab92644e44d8f438cb",
               "czce_px2509_historical_terms_v2"),
    "PX2511": ("px2511-listing-through-20261202", "c3983e64e5ad406fca3d983642af26c913b8681067ff13d4614a2ff625bc9e43",
               "czce_px2511_historical_terms_v2"),
    "PX2601": ("px2601-listing-through-20261202", "322d64fbcf931fdd779229ccc4cfc223bd4153a627c687abdf3c0c4b1948f8be",
               "czce_px2601_historical_terms_v2"),
    "PX2603": ("px2603-listing-through-20261202", "2c10dca7ea13980814cbed1c8a40859055cab1b8ef9cad0615266f4117473a0c",
               "czce_px2603_historical_terms_v2"),
    "PX2605": ("px2605-listing-through-20261202", "1bae77abac8175a8de58ec302cc550e7bf4918da247c311a7a54e59fae042175",
               "czce_px2605_historical_terms_v2"),
    "PX2607": ("px2607-listing-through-20261202", "67d2b92ed8a246ac8593f16cc31f005155fb1b1ab3bd97442fb4acb044d5374e",
               "czce_px2607_historical_terms_v2"),
    "PX2609": ("px2609-listing-through-20261202", "33271573d0033ab622b3e8d2b005c150deea6a4508d918a08b18b58f2ccbda4b",
               "czce_px2609_historical_terms_v2"),
    "PX2610": ("px2610-listing-through-20261202", "3c383c074483d6b90ea8b747e3d81b46e2466dc52b829cecad89830782a15242",
               "czce_px2610_historical_terms_v2"),
    "PX2611": ("px2611-listing-through-20261202", "4ba6efdca37b35875232d2fa8a686369a4416f2dd38acf1e7231de2acb13f5d8",
               "czce_px2611_historical_terms_v2"),
    "PX2612": ("px2612-listing-through-20261202", "077b5985e3b201705412317930a3e6ddd910ad4090f0fd5f3cc2f8a290051eba",
               "czce_px2612_historical_terms_v2"),
    "PX2701": ("px2701-listing-through-20261202", "086198b27d1fc3f6f577e92299932a0e01dbf21d296b7706ea047fa00d2879ab",
               "czce_px2701_historical_terms_v2"),
    "SH2405": ("sh2405-listing-through-20261202", "e77993de5f93a501456bb5ddb7a2b8995a5b94b62e50333c291190432b74a783",
               "czce_sh2405_historical_terms_v2"),
    "SH2409": ("sh2409-listing-through-20261202", "fe74a3897acf21c8638729d388da23bda20845661055ee5a28d2737bfd98793a",
               "czce_sh2409_historical_terms_v2"),
    "SH2501": ("sh2501-listing-through-20261202", "57fdcd6ab0cfd2d625149d93253255f08e9b319e4c1bcb715a3f4a4c9f55aadb",
               "czce_sh2501_historical_terms_v2"),
    "SH2505": ("sh2505-listing-through-20261202", "5ab4c87d97b5bb948953e8a02dd4eb62f940be92eb0d4a3862ff8c694389bc7b",
               "czce_sh2505_historical_terms_v2"),
    "SH2509": ("sh2509-listing-through-20261202", "69d10d7c29bcfa7ef0d4aec3a97512c2e6315e2dfd1e1ef7ab332074e3164f0b",
               "czce_sh2509_historical_terms_v2"),
    "SH2601": ("sh2601-listing-through-20261202", "1d339cfa14d20e51c3731fb13b543c324a886e740a6200f6bb4f097a936fedb9",
               "czce_sh2601_historical_terms_v2"),
    "SH2603": ("sh2603-listing-through-20261202", "388aae934a92ec16600560740a0372004b6ee60c3dd6ee3e314386a7aff81bcb",
               "czce_sh2603_historical_terms_v2"),
    "SH2605": ("sh2605-listing-through-20261202", "8fda7f5d291ff650acf480d8ed02cea392340dbea04a7cb3ec16e57b955bf377",
               "czce_sh2605_historical_terms_v2"),
    "SH2607": ("sh2607-listing-through-20261202", "a61b262cb7e4af1e319b69d6f8ad1f71488dd342a2e77a880c56fb3f568c032b",
               "czce_sh2607_historical_terms_v2"),
    "SH2609": ("sh2609-listing-through-20261202", "b80007f4ae3a2ab8a4153e6c7a6c445ad6ffa7d49b53df768a8ed8246c218928",
               "czce_sh2609_historical_terms_v2"),
    "SH2611": ("sh2611-listing-through-20261202", "bdbae5288a73597c071877c68f797557ac59274bfc5b6983fdc58f7e7cc006b3",
               "czce_sh2611_historical_terms_v2"),
    "SH2701": ("sh2701-listing-through-20261202", "001ebbb457767481c860f9f8fcd26fc00e6298503fde83ee7e3ccc1392bf2e3f",
               "czce_sh2701_historical_terms_v2"),
    "SI2308": ("si2308-2023-2026-timeline", "afbc54d869fa7cb46c3b1fd2eabbcc8f99024ebb2c2dde0e57d4328a217e07db",
               "gfex_si2308_2023_2026_dated_terms_v1"),
    "SI2309": ("si2309-2023-2026-timeline", "fc4d8e70bf4ccf835669ceef5d39802b05425464ff18d477d0fb2b9f6cc4364b",
               "gfex_si2309_2023_2026_dated_terms_v1"),
    "SI2310": ("si2310-2023-2026-timeline", "930eda0a506b272ac1943c17905fb19de1201953f4f11e093215dba9028bdbb8",
               "gfex_si2310_2023_2026_dated_terms_v1"),
    "SI2311": ("si2311-2023-2026-timeline", "367ebd0f507421d8d6889a831d54bef6ff6b21b46d023820559bcb56bb034a90",
               "gfex_si2311_2023_2026_dated_terms_v1"),
    "SI2312": ("si2312-2023-2026-timeline", "70ee534123f60d7ad34d9f7769b6019ec33eb25b8ebaac4934104ca952458557",
               "gfex_si2312_2023_2026_dated_terms_v1"),
    "SI2401": ("si2401-2023-2026-timeline", "d8c9844c2420ccc4351e1bc8571f5a166d114ea715b6acf8201f563e1ef59c35",
               "gfex_si2401_2023_2026_dated_terms_v1"),
    "SI2402": ("si2402-2023-2026-timeline", "b26e050c2339268e4ef68d79e238381beded94ab25fcab0c2568ab15eadfe72b",
               "gfex_si2402_2023_2026_dated_terms_v1"),
    "SI2403": ("si2403-2023-2026-timeline", "a0181277b216c8c8cf2d8b32dee24582ad365a1a3c3390607f9c0cb5472ec565",
               "gfex_si2403_2023_2026_dated_terms_v1"),
    "SI2404": ("si2404-2023-2026-timeline", "4a1a7e6a2448fb717d83e902de121350f24587f66753c02400d97a69cb3b022f",
               "gfex_si2404_2023_2026_dated_terms_v1"),
    "SI2405": ("si2405-2023-2026-timeline", "16b643689efc11f0d7153b83e708f4dca2c218497f5f1439d8edace7f25e1a78",
               "gfex_si2405_2023_2026_dated_terms_v1"),
    "SI2406": ("si2406-2023-2026-timeline", "ea83d80f4c6ae372e127ac4727b97c98b807ec8dd908b2915ac130509972f62e",
               "gfex_si2406_2023_2026_dated_terms_v1"),
    "SI2407": ("si2407-2023-2026-timeline", "04dcde06f9d77e472d34432217cf36aac568d847cfaa46d0df5aed68ffd89912",
               "gfex_si2407_2023_2026_dated_terms_v1"),
    "SI2409": ("si2409-2023-2026-timeline", "bc7de240cecc394e7ea1bbbc8c792cf9d02bd5964c3ecc009d84f18960d24db1",
               "gfex_si2409_2023_2026_dated_terms_v1"),
    "SI2411": ("si2411-2023-2026-timeline", "5e978d5680affa47c75bab729ccc4f63c34eab7825089456e214e10bac02845a",
               "gfex_si2411_2023_2026_dated_terms_v1"),
    "SI2412": ("si2412-2023-2026-timeline", "ab43bcacb620c8ac9c143132d69296d3484c1afa3a587523666f7129424983e1",
               "gfex_si2412_2023_2026_dated_terms_v1"),
    "SI2501": ("si2501-2023-2026-timeline", "cb828cc21eddab86140d0fbd8f43d2851f7a0d85e4073b37f8761984b0bdde85",
               "gfex_si2501_2023_2026_dated_terms_v1"),
    "SI2502": ("si2502-2023-2026-timeline", "7b5c5fac2e3573cf1d5d6f19068a54acc94402d6010fa8417d35bcf60e87feb0",
               "gfex_si2502_2023_2026_dated_terms_v1"),
    "SI2503": ("si2503-2023-2026-timeline", "612d4c5816ce1180d1fbb990e4999b607a9d8badfc8eb929c6a950db4e81ffe4",
               "gfex_si2503_2023_2026_dated_terms_v1"),
    "SI2505": ("si2505-2023-2026-timeline", "4898ae607473a5e76c4057bbad44fd112e4f7cbabe83ddfa7d69585bc5074913",
               "gfex_si2505_2023_2026_dated_terms_v1"),
    "SI2506": ("si2506-2023-2026-timeline", "8a221930b14dadf999914c685d8e5ef57c059d2cc49fbc02098a0d9bd0cc6fbe",
               "gfex_si2506_2023_2026_dated_terms_v1"),
    "SI2507": ("si2507-2023-2026-timeline", "18892361225260cb3ca86556e3a558e41709459c92695bca2d72f32d33346eb7",
               "gfex_si2507_2023_2026_dated_terms_v1"),
    "SI2509": ("si2509-2023-2026-timeline", "a1d914d7d17a2f1b7410b2449aea275b18a8bd41d6dd8c839d371d4f0c075f3f",
               "gfex_si2509_2023_2026_dated_terms_v1"),
    "SI2511": ("si2511-2023-2026-timeline", "cd031acd65eb3ea76ffe430a8ae6af2a8f7aa47c8e5336834be19156363c7d69",
               "gfex_si2511_2023_2026_dated_terms_v1"),
    "SI2601": ("si2601-2023-2026-timeline", "8992831bf4dc5fe734cd5a4ea0ff469adf6c907c61b135c030b3e384c63ef617",
               "gfex_si2601_2023_2026_dated_terms_v1"),
    "SI2605": ("si2605-2023-2026-timeline", "ea6f0cdd78763d258ddb524c42c38c7d2f6a07b4013eeac2dd6ba571b41feada",
               "gfex_si2605_2023_2026_dated_terms_v1"),
    "SI2609": ("si2609-2023-2026-timeline", "a825591991728e5542eb67339d49a758fc6791d795a019376747bd0c26648e5f",
               "gfex_si2609_2023_2026_dated_terms_v1"),
    "SI2611": ("si2611-2023-2026-timeline", "f12c33080da2c929f0f0e5cedb1da247f129cc91c804c8680664aa786986195b",
               "gfex_si2611_2023_2026_dated_terms_v1"),
    "SI2612": ("si2612-2023-2026-timeline", "da8302f18d28c7b2662c8b22314d6a8a42388bd4bffa8820bf81b64c3bd00915",
               "gfex_si2612_2023_2026_dated_terms_v1"),
    "SI2701": ("si2701-2023-2026-timeline", "215dd9d609d69d39b333331da0ce19b1fe922f07057e6807304aa358c8f4a0e8",
               "gfex_si2701_2023_2026_dated_terms_v1"),
    "JM2305": ("jm2305-2023-2026-timeline", "6648ec987ce20c3ae8c87c9b0c801225b5eff76324173d11ee88f62593f6461a",
               "dce_jm2305_2023_2026_dated_terms_v1"),
    "JM2309": ("jm2309-2023-2026-timeline", "37e14036727200388b3b504fc2029f8bd32f78a8b4d9f48e2dabb294f789cfa1",
               "dce_jm2309_2023_2026_dated_terms_v1"),
    "JM2401": ("jm2401-2023-2026-timeline", "7915fca65db58108a0a2d846fe8acb4ad248d982c9451cf46f2c527d0788fbb8",
               "dce_jm2401_2023_2026_dated_terms_v1"),
    "JM2405": ("jm2405-2023-2026-timeline", "ccd45be1b59ab56449436a2066c4ce0307c20ec296aae5f1acf185a44291edd1",
               "dce_jm2405_2023_2026_dated_terms_v1"),
    "JM2409": ("jm2409-2023-2026-timeline", "136aefe4e765eba9aaf788aff0de4a53362da8612c2c5bc9b253a8751ea6d5be",
               "dce_jm2409_2023_2026_dated_terms_v1"),
    "JM2501": ("jm2501-2023-2026-timeline", "4c5d06dbb357035ff04bf56e4479af37eef8b99adcefdbef95e9a58b06bbf7ae",
               "dce_jm2501_2023_2026_dated_terms_v1"),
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
    "JM2609": ("jm2609-2023-2026-timeline", "7167ef82ccb7619810d095293775ada2d9593b604caa171df7953fae1581ece0",
               "dce_jm2609_2023_2026_dated_terms_v1"),
    "JM2701": ("jm2701-2023-2026-timeline", "561c3afb776cb581c9eea6b00d006aa16f89ff3bad33f333a93ae3f892a29c76",
               "dce_jm2701_2023_2026_dated_terms_v1"),
    "P2305": ("p2305-2023-2026-timeline", "c94be22768f6afa99dc9d159a552a6deaa479d72ea7c738596b63f494b6ae911",
               "dce_p2305_2023_2026_dated_terms_v1"),
    "P2309": ("p2309-2023-2026-timeline", "c074b82b49e2c693392488374b922a5e8ab2f333c061f565eb0ac4589368aa28",
               "dce_p2309_2023_2026_dated_terms_v1"),
    "P2401": ("p2401-2023-2026-timeline", "9616a65e88ce4084667216498191e80d0398dfd8c982965484f2c1d1766493f5",
               "dce_p2401_2023_2026_dated_terms_v1"),
    "P2405": ("p2405-2023-2026-timeline", "7b7635ab86440f7da57ab170f1cf27314145b72c2067fee4769c0931071a2e6b",
               "dce_p2405_2023_2026_dated_terms_v1"),
    "P2409": ("p2409-2023-2026-timeline", "4e42cdc270a51eac8c0ad62a5b4e2fb59a3e678693e8ab76ade60b1f1b8caefa",
               "dce_p2409_2023_2026_dated_terms_v1"),
    "P2501": ("p2501-2023-2026-timeline", "eadb79fb365496716ffb8415c8f70e59ee81199cd03e90e9a93dc0cc344b0e25",
               "dce_p2501_2023_2026_dated_terms_v1"),
    "P2505": ("p2505-2023-2026-timeline", "68e26f82aa139563cf0ed9ef3ba382e093135c1df33f82899c2c1eb669fe2864",
               "dce_p2505_2023_2026_dated_terms_v1"),
    "P2509": ("p2509-2023-2026-timeline", "8fdab080e5b23b59838e7054ffc3f189583bc13d3acfb284d5d859b6f4125ee3",
               "dce_p2509_2023_2026_dated_terms_v1"),
    "P2601": ("p2601-2023-2026-timeline", "eebe162de75ed61b8958d4b69762c70855ffcda65a1d6f654e40f8deefecd5d9",
               "dce_p2601_2023_2026_dated_terms_v1"),
    "P2605": ("p2605-2023-2026-timeline", "ee2c204e81179c2172ecc137075d5a642872d13ab04526c37bfc60e6a4e36e59",
               "dce_p2605_2023_2026_dated_terms_v1"),
    "P2609": ("p2609-2023-2026-timeline", "b83e6ee14cb017a3c88f6791401d7c33d11cfe5707df5e15a836209d76c6a8f9",
               "dce_p2609_2023_2026_dated_terms_v1"),
    "P2701": ("p2701-2023-2026-timeline", "274ddd879c82f454b9ea0677d322ffb466d8fbf5c2192567c6074cfbb26b6ac4",
               "dce_p2701_2023_2026_dated_terms_v1"),
    "J2305": ("j2305-2023-2026-timeline", "947548ae2e3dff5fc81ce063a349a1367709f60953c832b1d6223c4199a449cd",
               "dce_j2305_2023_2026_dated_terms_v1"),
    "J2309": ("j2309-2023-2026-timeline", "402c1a9108cdf8501aa2f7917bf165bf8eb2ba9e36810250fe788949e15a14c3",
               "dce_j2309_2023_2026_dated_terms_v1"),
    "J2401": ("j2401-2023-2026-timeline", "af73991b190d9019aba58dc6b5ae855a96848a159938c2bf636483c1822f9fb5",
               "dce_j2401_2023_2026_dated_terms_v1"),
    "J2405": ("j2405-2023-2026-timeline", "9e1c6cb27bee2a37348653093a4e957571004f9a2348c3debf833c58aae05e66",
               "dce_j2405_2023_2026_dated_terms_v1"),
    "J2409": ("j2409-2023-2026-timeline", "579491a2aff9b2d48c97bcdb015e26cadf077f56eeee000ed3c73ae38eddcd96",
               "dce_j2409_2023_2026_dated_terms_v1"),
    "J2501": ("j2501-2023-2026-timeline", "fdff19b2e90addbfd0330e1cacbd68af1266670f7fce957ce90ffab793b768c3",
               "dce_j2501_2023_2026_dated_terms_v1"),
    "J2505": ("j2505-2023-2026-timeline", "0184f3bd83b01633dea629ee847b7292086d89991bb1fe1af162a2739f2e4dcf",
               "dce_j2505_2023_2026_dated_terms_v1"),
    "J2509": ("j2509-2023-2026-timeline", "c8f8d882dcc9f7200f6414750a769aa891514acd1be2d84571d97fb685d9ace6",
               "dce_j2509_2023_2026_dated_terms_v1"),
    "J2601": ("j2601-2023-2026-timeline", "43e6c07100469e009f2612401e6f73de46768b5fefae59afe9621b3d3b137d2f",
               "dce_j2601_2023_2026_dated_terms_v1"),
    "J2605": ("j2605-2023-2026-timeline", "21b942243e6a879d7f103256809e2a05867a662ced49286ea27c3b6d7db1607b",
               "dce_j2605_2023_2026_dated_terms_v1"),
    "J2609": ("j2609-2023-2026-timeline", "f273dcc548cd1acc12e90bafe35c6dbe89c19ef966980d0af4aefd7ae8f11c4e",
               "dce_j2609_2023_2026_dated_terms_v1"),
    "J2701": ("j2701-2023-2026-timeline", "c114a9ca77b209c8f1a6ebb14346f01ebc95bbe2f20046dbb971f2a1fb882d51",
               "dce_j2701_2023_2026_dated_terms_v1"),
    "I2305": ("i2305-2023-2026-timeline-warmup", "867d39c8f94333d933da5856543040f2120d8b07aba26d4ba8a412a1be8b0cc1",
               "dce_i2305_2023_2026_dated_terms_v2"),
    "I2309": ("i2309-2023-2026-timeline-warmup", "1624fd10b692bc6cb0d013df1ab304db0e15a684c7b5ee91fa9b54a12de9ba3f",
               "dce_i2309_2023_2026_dated_terms_v2"),
    "I2401": ("i2401-2023-2026-timeline-warmup", "9865bb240acb117eb013c50ce4226b2840027cdced96efc0ff8cb35ea48b3518",
               "dce_i2401_2023_2026_dated_terms_v2"),
    "I2405": ("i2405-2023-2026-timeline-warmup", "aa01230283aa069f2647656351d34e9db13d27690a52ae87845c0f194fdafab3",
               "dce_i2405_2023_2026_dated_terms_v2"),
    "I2409": ("i2409-2023-2026-timeline-warmup", "dcb22d381085b66b89aaa4ddd5383a6042909e1d7bd2bb8315130c93723b7c65",
               "dce_i2409_2023_2026_dated_terms_v2"),
    "I2501": ("i2501-2023-2026-timeline-warmup", "ff6f154d0c210d7067c1df45e7769b3ea331dd8e99689f0f6b0479e0c23f8cd5",
               "dce_i2501_2023_2026_dated_terms_v2"),
    "I2505": ("i2505-2023-2026-timeline-warmup", "82d9ba48e161b39bcf166ac078cb7fcc66941c9c0cb5af8e54e78fd09647a027",
               "dce_i2505_2023_2026_dated_terms_v2"),
    "I2509": ("i2509-2023-2026-timeline-warmup", "9674385e341cdcccad332b765dd6aa280b0eb0d52f8157bfdb48a59417c75138",
               "dce_i2509_2023_2026_dated_terms_v2"),
    "I2601": ("i2601-2023-2026-timeline-warmup", "1650729260e348ab62354c2939c1462ca95cb52e09c2d6145eabb09201aa0815",
               "dce_i2601_2023_2026_dated_terms_v2"),
    "I2605": ("i2605-2023-2026-timeline-warmup", "40e811857080d44e47dd1aab5c681bc2223fbd1233683b1b62fe1d86ee9c99e8",
               "dce_i2605_2023_2026_dated_terms_v2"),
    "I2609": ("i2609-2023-2026-timeline-warmup", "56f771946a4fa6ad5b5c12d8c49fb3b4690efd9cae344dc063146101bc42d3a6",
               "dce_i2609_2023_2026_dated_terms_v2"),
    "I2701": ("i2701-2023-2026-timeline-warmup", "2031ef6f302719d459c4cd5e75d055717c2ee38e472bfe61e8d25269d3797a9f",
               "dce_i2701_2023_2026_dated_terms_v2"),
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
    "M2701": ("m2701-20261102-20261201", "4b7848d5f11d299b378bd58299a302584f40a5721e783e4c9efb7e010d68a0d7",
              "dce_m2701_20261102_20261201_dated_terms_v1"),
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
    "AP2701": ("ap2701-20261016-20261123", "4dd163806943f84d386aacfbf708327a3d9d214e45990fd486334066a773b67b",
               "czce_ap2701_20261016_20261123_dated_terms_v1"),
    "PF2701": ("pf2701-20261016-20261201", "48f6bcf7b08190a813201b3261a8a8e61b7797fe9e5bfe61a9597a45473d6918",
               "czce_pf2701_20261016_20261201_dated_terms_v1"),
    "PK2703": ("pk2703-20261016-20261201", "6054115b12f1489052515d3e57eba30ec089b3650dc6d204e331d8f739657a18",
               "czce_pk2703_20261016_20261201_dated_terms_v1"),
    "SF2701": ("sf2701-20261016-20261201", "1ef4ea36cb0831ad1afce0a8b91232cfe2b170652e6c7a16cbc8b3efed2f715b",
               "czce_sf2701_20261016_20261201_dated_terms_v1"),
    "CJ2409": ("cj2409-20240619-20240725", "2fe80792e05241db782b5dc63fff1dfed5999a01f8ca94de2be9e5dde16df4fd",
               "czce_cj2409_20240619_20240725_dated_terms_v1"),
    "UR2409": ("ur2409-20240701-20240814", "8ae58eee062910e8e4bf96b6eee43814037f7b08850e7acc1fce69fa05a15968",
               "czce_ur2409_20240701_20240814_dated_terms_v1"),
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
MAX_PROFILE_BYTES = 128 * 1024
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
    if product in CFFEX_INDEX_PRODUCTS:
        return index_combination_admitted(product, strategy, frequency)
    minimum_size = product in MINIMUM_SIZE_PRODUCTS or (product == "si" and strategy == "newow_trend")
    return (minimum_size and strategy in {"newow_trend", "newow_oscillation"}
            and frequency in {"15m", "30m", "60m"})


def _reviewed_terms(contract: str, minimum_order_size: bool) -> tuple[str, str, str] | None:
    if minimum_order_size and contract in REVIEWED_MINIMUM_COSTS:
        return REVIEWED_MINIMUM_COSTS[contract]
    return REVIEWED_COSTS.get(contract)


def reviewed_cost_path(contract: str, *, minimum_order_size: bool = False) -> Path | None:
    if minimum_order_size and (path := ao_execution.profile_path(contract)) is not None:
        return path
    if terms := _reviewed_terms(contract, minimum_order_size):
        if spec := registered_product(contract[:-4].lower()):
            return Path(__file__).with_name("inputs") / f"{spec.exchange.lower()}-{terms[0]}.json"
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
    gfex_daily_limit_evidence: dict | None = None,
    minimum_market_bounds: dict[date, tuple[int, int, int]] | None = None,
    verified_sessions: tuple["Session", ...] | None = None,
) -> "OpeningBudget | None":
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
    opening_budget = None
    if gfex_daily_limit_evidence is not None:
        if published_limit is not None:
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        same_session_slots = None
        scoped_ps = contract[:-4] == "PS" and minimum_market_bounds and verified_sessions is not None
        enforce_filled_cap = bool(scoped_ps and signal_frequency == "15m")
        if scoped_ps and signal_frequency in {"15m", "30m"}:
            same_session_slots = _verified_daily_opening_slots(dated_rows, verified_sessions, continuous_minutes,
                                                             signal_frequency)
        gfex_opening_budget = _verify_gfex_daily_limits(
            contract, dated_rows, gfex_daily_limit_evidence, max_open_lots, minimum_market_bounds,
            same_session_slots=same_session_slots, enforce_filled_cap=enforce_filled_cap,
        )
        if same_session_slots is not None:
            policy = PS_GROSS_OPENING_BUDGET if enforce_filled_cap else PS_SAME_SESSION_OPENING_BUDGET
            opening_budget = OpeningBudget(policy, gfex_opening_budget)
    elif published_limit is None:
        _verify_czce_daily_limits(
            contract, dated_rows, czce_daily_limit_evidence, max_open_lots, minimum_market_bounds,
        )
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
    return opening_budget


def _verified_daily_opening_slots(dated_rows, sessions, max_minutes, signal_frequency):
    from .native_signal_bars import intraday_opening_slots
    from .plus_inputs import MINUTE

    day_sessions = defaultdict(list)
    for session in sessions:
        day_sessions[session.day].append(session)
    slots = {}
    for day in dated_rows:
        windows = tuple(day_sessions[day])
        if sum((window.end - window.start) // MINUTE for window in windows) > max_minutes:
            raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
        slots[day] = intraday_opening_slots(windows, signal_frequency)
    return slots


def _verify_gfex_daily_limits(
    contract: str, dated_rows: dict[date, dict], evidence: dict, max_open_lots: int,
    minimum_market_bounds: dict[date, tuple[int, int, int]] | None,
    *, same_session_slots: dict[date, int] | None = None, enforce_filled_cap: bool = False,
) -> dict[date, tuple[int, int | None]]:
    if (evidence.get("source") != GFEX_DATED_DAILY_LIMIT or evidence.get("physical_contract") != contract
            or not _SHA256.fullmatch(str(evidence.get("dated_rule_review_sha256")))):
        raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
    first_cap = date.fromisoformat(evidence["first_cap_trading_date"])
    budget = {}
    for day, row in dated_rows.items():
        proof = evidence.get("trading_days", {}).get(day.isoformat(), {})
        limit = proof.get("gross_daily_client_open_cap")
        minimum_open, minimum_close, maximum = (minimum_market_bounds or {}).get(day, (1, 1, 1000))
        if (not proof.get("cap_source") or not proof.get("minimum_source")
                or proof.get("before_initial_cap_published") is not (day < first_cap)
                or (proof.get("minimum_open_lots"), proof.get("minimum_close_lots"),
                    proof.get("maximum_market_lots")) != (minimum_open, minimum_close, maximum)):
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        slots = max_open_lots if same_session_slots is None else same_session_slots[day]
        budget[day] = (slots, limit)
        if day < first_cap and limit is None and row["max_order_quantity"] is None:
            continue
        if (type(limit) is not int or limit <= 0 or row["max_order_quantity"] is None
                or Decimal(row["max_order_quantity"]) != limit):
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        # In the guarded policy each submission reserves room for one full order
        # against the actual gross filled count. Require at least one legal order.
        required = minimum_open if enforce_filled_cap else slots * minimum_open
        if limit < required:
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT")
    return budget


def _verify_czce_daily_limits(
    contract: str, dated_rows: dict[date, dict], evidence: dict | None, max_open_lots: int,
    minimum_market_bounds: dict[date, tuple[int, int, int]] | None,
) -> None:
    # Only pinned exchange tables can establish a dated cap or its absence.
    if (
        not evidence or evidence.get("source") not in {CZCE_NO_PUBLISHED_DAILY_LIMIT, CZCE_DATED_DAILY_LIMIT}
        or evidence.get("physical_contract") != contract
    ):
        raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
    witnesses = evidence.get("trading_days", {})
    for day, row in dated_rows.items():
        proof = witnesses.get(day.isoformat(), {})
        cleared = proof.get("clearing_limit")
        if (
            proof.get("exchange_contract") != contract[:-4] + contract[-3:]
            or not isinstance(cleared, str) or cleared != proof.get("reference_limit")
            or not all(_SHA256.fullmatch(str(proof.get(key))) for key in ("clearing_sha256", "reference_sha256"))
        ):
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        if cleared == "":
            if row["max_order_quantity"] is not None:
                raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
            continue
        if (
            evidence["source"] != CZCE_DATED_DAILY_LIMIT
            or not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", cleared)
            or row["max_order_quantity"] is None
        ):
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        limit = int(cleared.replace(",", ""))
        if Decimal(row["max_order_quantity"]) != limit:
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        size = minimum_market_bounds[day][0] if minimum_market_bounds else 1
        if limit < max_open_lots * size:
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_INSUFFICIENT")


@dataclass(frozen=True, slots=True)
class OpeningBudget:
    policy: str
    days: dict[date, tuple[int, int | None]]

    def identity(self) -> dict:
        return {"opening_budget_policy": self.policy,
                "opening_budget_by_day": {day.isoformat(): {"slots": slots, "gross_daily_open_cap": cap}
                                          for day, (slots, cap) in self.days.items()}}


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
    quantity_limits: dict[date, tuple[int, int, int | None]] | None = None
    minimum_market_bounds: dict[date, tuple[int, int, int]] | None = None
    opening_budget: OpeningBudget | None = None

    def order_quantity_admitted(self, day: date, quantity: int, *, opening: bool, opened_today: int) -> bool:
        """Check one physical order and the gross, two-sided daily opening total."""
        if type(quantity) is not int or type(opened_today) is not int or opened_today < 0:
            return False
        bounds = (self.quantity_limits or {}).get(day)
        if bounds is None:
            return False
        minimum, maximum, daily_open_limit = bounds
        return minimum <= quantity <= maximum and (
            not opening or daily_open_limit is None or opened_today + quantity <= daily_open_limit
        )

    @classmethod
    def read_historical_costs(cls, index: Path, contract: str, days, *, supplement=None) -> "DatedCosts":
        """Read exact money inputs independently of the order admission check."""
        required = tuple(days)
        historical = read_cost_slice(index, contract, required, supplement_days=frozenset(supplement or {}))
        original_rows = (supplement or {}) | historical.rows
        dated_archive = {day: original_rows[day] for day in required}
        settlement = {}
        effective = {}
        cost_keys = (
            "long_margin_ratio", "short_margin_ratio", "open_commission", "close_commission",
            "close_commission_today", "commission_type",
        )
        try:
            rows = {day: {key: row[key] for key in cost_keys} for day, row in dated_archive.items()}
            for day, archived in dated_archive.items():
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
            "rows": [dated_archive[day] for day in sorted(dated_archive)],
        })
        profile = {
            INTRADAY_INDEX_SHA256: INTRADAY_PROFILE,
            COMBINED_COST_INDEX_SHA256: COMBINED_COST_PROFILE, CFFEX_COST_INDEX_SHA256: CFFEX_COST_PROFILE,
            CFFEX_HOURLY_TREND_COST_INDEX_SHA256: CFFEX_HOURLY_TREND_COST_PROFILE,
        }.get(historical.index_sha256, HISTORICAL_COST_PROFILE)
        return cls(
            historical.member, historical.member_sha256, rows_hash, rows, settlement, contract,
            profile, (historical.index_sha256,), effective, historical_costs=historical,
        )

    @classmethod
    def load(
        cls, path: Path | None, contract: str, days, *, signal_frequency: str | None = None,
        minimum_order_size: bool = False, verified_sessions: tuple["Session", ...] | None = None,
    ) -> "DatedCosts":
        required = tuple(days)
        if contract[:-4].lower() in CFFEX_INDEX_PRODUCTS:
            if path is None or path.name != "index.json" or not minimum_order_size:
                raise BacktestError("PLUS_CFFEX_TERMS_UNVERIFIED")
            historical = cls.read_historical_costs(path, contract, required)
            # CFFEX stock index futures use size 1–10 for market orders and
            # cap speculative daily opening per contract at 500 lots.
            if signal_frequency not in GUIDED_INTRADAY_PERIODS or not verified_sessions:
                raise BacktestError("PLUS_CFFEX_TERMS_UNVERIFIED")
            slots = _verified_daily_opening_slots(historical.rows, verified_sessions, 240, signal_frequency)
            archived = historical.historical_costs.rows
            for day, row in archived.items():
                policy = ("cffex_fixed_cny1_per_order_message_v1" if day < cffex_reporting.TIERED_FROM
                          else "cffex_20260601_graduated_order_messages_v1")
                if (row.get("market_order") != {"minimum_quantity": 1, "maximum_quantity": 10, "gross_day_open_limit": 500}
                        or (row.get("reporting_fee") or {}).get("fee_schedule") != policy):
                    raise BacktestError("PLUS_CFFEX_TERMS_UNVERIFIED")
            bounds = {day: (1, 1, 10) for day in required}
            return replace(historical, minimum_market_bounds=bounds,
                           opening_budget=OpeningBudget(cffex_reporting.OPENING_LIMIT_POLICY,
                                                        {day: (slots[day], 500) for day in required}))
        ao_launch = (contract == ao_listing.CONTRACT and required and path and path.name == "index.json"
                     and all(ao_listing.FIRST_DAY <= day.isoformat() <= ao_listing.LAST_DAY for day in required))
        # Keep the existing one-lot market-price profile available to callers without a dated Session.
        ao_legacy = contract == "AO2701" and verified_sessions is None
        if minimum_order_size and not ao_launch and not ao_legacy and contract in ao_execution.PROFILE_PINS:
            terms_path, pin, dated, bounds = ao_execution.read_profile(contract, required, signal_frequency, verified_sessions)
            phases = {day: date.fromisoformat(row["effective_successor"]) for day, row in dated.items()
                      if row["effective_successor"] is not None}
            return cls(
                terms_path, pin, digest({"profile": pin, "trading_days": [day.isoformat() for day in dated]}),
                {day: {key: row[key] for key in ao_execution.MONEY_FIELDS} for day, row in dated.items()},
                {day: row["settlement_margin"] for day, row in dated.items()},
                contract, f"shfe_{contract.lower()}_dated_timeline_v1", ao_execution.PRICE_RULES, phases,
                order_policy=ao_execution.POLICY, order_policy_evidence_sha256=pin, minimum_market_bounds=bounds,
            )
        existing_launch = (contract == ec_transition.LAUNCH_CONTRACT
                           and set(required) <= ec_transition.LAUNCH_ORDER_DAYS | ec_transition.LAUNCH_EXTENSION_DAYS)
        existing_transition = contract == ec_transition.CONTRACT and set(required) <= ec_transition.ORDER_DAYS
        if (path and path.name == "index.json" and minimum_order_size and contract in ec_reviewed.FILES
                and not existing_launch and not existing_transition):
            terms, terms_sha, member_sha, sources, daily = ec_reviewed.read(contract, required)
            opening = ec_reviewed.opening_budget(daily, sources, signal_frequency, verified_sessions)
            supplement = dict(ec_reviewed.supplemental_rows(contract, daily))
            historical = cls.read_historical_costs(path, contract, required, supplement=supplement)
            ec_reviewed.verify_costs(historical, member_sha, required, supplement)
            return replace(
                historical, path=terms, order_terms_sha256=terms_sha,
                rows_sha256=digest({"dated_costs": historical.rows_sha256, "order_terms": terms_sha}),
                evidence=historical.evidence + tuple(sources.values()) + (ec_reviewed.LIMIT_ORDER_CONFIRMATION,),
                order_policy=ec_reviewed.POLICY, order_policy_evidence_sha256=terms_sha,
                opening_budget=OpeningBudget(ec_reviewed.POLICY, opening),
            )
        index = path if path and path.name == "index.json" else None
        supplement_silicon_warmup = minimum_order_size and contract.startswith("SI") and contract in REVIEWED_MINIMUM_COSTS
        historical = cls.read_historical_costs(index, contract, required) if index and not supplement_silicon_warmup else None
        if historical and historical.profile_id == INTRADAY_PROFILE:
            if minimum_order_size:
                raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
            return _dce_intraday_costs(historical, signal_frequency, verified_sessions)
        if historical and contract == ec_transition.CONTRACT and set(required) <= ec_transition.ORDER_DAYS:
            ec_transition.check_limit_order_terms(required, historical.historical_costs.rows,
                                                  historical.margin_at_settlement, signal_frequency)
            return replace(
                historical, rows_sha256=digest({"dated_costs": historical.rows_sha256, "policy": ec_transition.POLICY,
                                               "order_sources": ec_transition.ORDER_EVIDENCE_SHA256}),
                evidence=historical.evidence + ec_transition.EXECUTION_EVIDENCE,
                order_policy=ec_transition.POLICY, order_policy_evidence_sha256=ec_transition.ORDER_EVIDENCE_SHA256,
            )
        if historical and contract == ec_transition.LAUNCH_CONTRACT and minimum_order_size:
            archived = historical.historical_costs.rows
            proof = ec_transition.load_launch_extension(contract, required)
            if proof is not None:
                ec_transition.check_launch_extension_terms(
                    required, archived, historical.margin_at_settlement, historical.effective_at_settlement,
                    signal_frequency, proof,
                )
                return replace(
                    historical, path=ec_transition.LAUNCH_EXTENSION_PATH,
                    order_terms_sha256=ec_transition.LAUNCH_EXTENSION_SHA256,
                    rows_sha256=digest({"dated_costs": historical.rows_sha256, "policy": ec_transition.LAUNCH_EXTENSION_POLICY,
                                        "order_sources": ec_transition.LAUNCH_EXTENSION_SHA256}),
                    evidence=historical.evidence + ec_transition.launch_extension_evidence(proof, required),
                    order_policy=ec_transition.LAUNCH_EXTENSION_POLICY,
                    order_policy_evidence_sha256=ec_transition.LAUNCH_EXTENSION_SHA256,
                )
            ec_transition.check_launch_order_terms(required, archived, historical.margin_at_settlement, signal_frequency)
            return replace(
                historical,
                rows_sha256=digest({"dated_costs": historical.rows_sha256, "policy": ec_transition.LAUNCH_POLICY,
                                    "order_sources": ec_transition.LAUNCH_ORDER_EVIDENCE_SHA256}),
                evidence=historical.evidence + ec_transition.LAUNCH_EXECUTION_EVIDENCE,
                order_policy=ec_transition.LAUNCH_POLICY,
                order_policy_evidence_sha256=ec_transition.LAUNCH_ORDER_EVIDENCE_SHA256,
            )
        if historical and contract == ao_listing.CONTRACT and minimum_order_size:
            evidence = ao_listing.check_order_terms(required, historical, signal_frequency, verified_sessions)
            return replace(
                historical,
                rows_sha256=digest({"dated_costs": historical.rows_sha256, "policy": ao_listing.POLICY,
                                    "order_sources": ao_listing.ORDER_EVIDENCE_SHA256}),
                evidence=historical.evidence + evidence,
                order_policy=ao_listing.POLICY,
                order_policy_evidence_sha256=ao_listing.ORDER_EVIDENCE_SHA256,
            )
        reviewed = _reviewed_terms(contract, minimum_order_size)
        spec = registered_product(contract[:-4].lower())
        if historical and (not reviewed or spec is None or spec.exchange not in {"DCE", "CZCE", "GFEX"}):
            raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
        if reviewed:
            path = reviewed_cost_path(contract, minimum_order_size=minimum_order_size and not ao_legacy)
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
            gfex_daily_limit_evidence = None
            if reviewed:
                _, expected, profile = reviewed
                if artifact_sha256 != expected:
                    raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
                if spec is None:
                    raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
                exchange = spec.exchange.lower()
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
                if exchange == "gfex":
                    gfex_daily_limit_evidence = sources.get("gfex_daily_opening_limit")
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
            if contract[:-4] in ("JM", "I") and market_order and "daily_opening_limit_evidence" in market_order:
                quantity_limits = {}
                for day, row in requested_rows.items():
                    day_key = day.isoformat()
                    phases = [phase for phase in market_order["daily_opening_limit_evidence"]
                              if phase.get("effective", phase["start"] if contract[:-4] == "I" else "9999-12-31")
                              <= phase["start"] <= day_key <= phase["end"]]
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
            opening_budget = None
            if reporting is not None:
                opening_budget = _verify_order_budgets(
                    contract, requested_rows, market_order, reporting, signal_frequency,
                    czce_daily_limit_evidence=czce_daily_limit_evidence,
                    gfex_daily_limit_evidence=gfex_daily_limit_evidence,
                    minimum_market_bounds=minimum_market_bounds, verified_sessions=verified_sessions,
                )
        except BacktestError:
            raise
        except (OSError, TypeError, ValueError, KeyError, InvalidOperation):
            raise BacktestError("PLUS_COST_PROFILE_UNREADABLE") from None
        settlement = {day: by_day[effective.get(day, day)] for day in required}
        if index and supplement_silicon_warmup:
            margin_fields = ("long_margin_ratio", "short_margin_ratio")
            supplement = {
                day: {
                    **row,
                    "settlement_margin": {field: settlement[day][field] for field in margin_fields},
                    "settlement_changes": {
                        field: {"phase": "preceding_close_settlement", "successor": effective[day].isoformat()}
                        for field in margin_fields if row[field] != settlement[day][field]
                    },
                }
                for day, row in requested_rows.items()
            }
            # Preserve the frozen archive wherever it covers the day. The common
            # comparison below also rejects conflicting fees or settlement terms.
            historical = cls.read_historical_costs(index, contract, required, supplement=supplement)
        if opening_budget is not None:
            rows_sha256 = digest({"dated_terms": rows_sha256, **opening_budget.identity()})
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
            identity = {"dated_costs": historical.rows_sha256, "order_terms": artifact_sha256}
            if opening_budget is not None:
                identity.update(opening_budget.identity())
            return replace(
                historical, path=path, order_terms_sha256=artifact_sha256,
                quantity_limits=quantity_limits, minimum_market_bounds=minimum_market_bounds,
                rows_sha256=digest(identity), evidence=historical.evidence + evidence, opening_budget=opening_budget,
            )
        return cls(
            path, artifact_sha256, rows_sha256, requested_rows, settlement,
            contract, profile, evidence, {day: successor for day, successor in effective.items() if day in required},
            quantity_limits=quantity_limits, minimum_market_bounds=minimum_market_bounds, opening_budget=opening_budget,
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
        if self.opening_budget is not None:
            snapshot.update(self.opening_budget.identity())
        if self.order_policy is not None:
            snapshot.update(order_policy=self.order_policy,
                            order_policy_evidence_sha256=self.order_policy_evidence_sha256)
            snapshot["limit_order_trading_days"] = [day.isoformat() for day in self.rows]
        return snapshot

    def validate_activation(self, start: date) -> None:
        # Pre-activation rows in the November archive warm the indicator only.
        if self.profile_id == INTRADAY_PROFILE:
            activation = {"JD2701": date(2026, 11, 17), "EB2701": date(2026, 11, 23)}
            if start < activation.get(self.contract, date(2026, 11, 16)) or start not in self.rows:
                raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")

    def verify_unchanged(self) -> None:
        if self.order_policy == ao_listing.POLICY:
            ao_listing.verify_unchanged()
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


def _dce_intraday_costs(costs: DatedCosts, frequency, sessions) -> DatedCosts:
    # These six physical contracts have no separate opening cap listed in the
    # reviewed schedule. Keep the null separate from the one-order maximum.
    if (frequency not in GUIDED_INTRADAY_PERIODS or not sessions or costs.historical_costs is None
            or costs.contract not in {"A2701", "EB2612", "EB2701", "EG2701", "JD2612", "JD2701"}):
        raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
    maximum = 300 if costs.contract.startswith("JD") else 1000
    expected = {"minimum_quantity": 1, "maximum_quantity": maximum, "gross_day_open_limit": None}
    for row in costs.historical_costs.rows.values():
        if (row.get("market_order") != expected or row["max_order_quantity"] is not None
                or Decimal(row["min_order_quantity"]) != 1
                or row.get("reporting_fee") != {"fee_schedule": "dce_20260601_first_4000_zero_v1"}):
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
    # One lot per signal, at most three messages per native minute including
    # cancellation and switch close. No additional reporting fee below 4000.
    slots = _verified_daily_opening_slots(costs.rows, sessions, 345, frequency)
    budget = OpeningBudget(DCE_INTRADAY_BUDGET, {day: (count, None) for day, count in slots.items()})
    return replace(costs, opening_budget=budget)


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
