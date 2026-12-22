"""One offline research focus. No Paper policy, strategy registration or order permission."""

RESEARCH_ID = "subing_jm_v5_atr"
# The pair is ordered by one-tick baseline, then two-tick stress. Never pool windows.
RUNS = {
    "holdout": (
        "c838caa972719bfc61e2e2cb38109e9a5fb89c51d200838ea7d3e3589603d501",
        "837b3a42ad1840904c3096a61e7bdaca92f28d4d5f45f6b64363ebc5d2f926d6",
    ),
    "development": (
        "1202d6b067ba8af7235a24c995619328c6d47922b71191882f7d98892f1feb1a",
        "8c70242646d141323a14dd365f139b2d53e2ce3892e94055ec1560dd1884a874",
    ),
}


def research_focus() -> dict:
    return {
        "research_id": RESEARCH_ID,
        "name": "焦煤 JM · 苏冰 V5 + ATR",
        "product": "jm",
        "frequency": "15m",
        "scope": "15 分钟双向入场，30 和 60 分钟确认趋势。空头另需同实月已确认的 60 分钟牛哇蓝色趋势。",
        "entry_filter": "只过滤新开仓。已完成的 5 分钟 ATR(14) / 收盘价须高于此前 60 个比值的中位数。",
        "qualification": "2022 年历史留出仍亏损，仅闭合 18 笔，未达到预设的 30 笔。尚未接入共享 Paper。",
        "runs": RUNS,
    }
