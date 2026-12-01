"""Research-only BD directory projection and links to archived historical runs."""

from guiyi_quant.bd_strategy import FORMULA_VERSION, PROFILE_ID, STRATEGY_ID

from .reads import projection, version

SOURCE = "回测中心 · BD 双仓历史研究"


def overview():
    return {
        "source": SOURCE, "capability": {"30m": ["rb", "i", "ur"]},
        "input_requirements": ["30m completed signal", "physical contract 1m execution"],
        "allowed_uses": ["historical_research"], "result_owner": "回测中心",
        "references": [version("formula", FORMULA_VERSION, SOURCE), version("profile", PROFILE_ID, SOURCE)],
    }


def research_only():
    return projection(SOURCE, "RESEARCH_ONLY")


def evidence():
    from app.backtest_center.store import RunStore
    from app.backtest_center.worker import Settings

    try:
        store = RunStore.open_reader(Settings.local().path)
    except FileNotFoundError:
        return projection(SOURCE, "NOT_PUBLISHED")
    run = store.list(strategy_id=STRATEGY_ID, limit=1, offset=0)["latest_success"]
    if run is None:
        return projection(SOURCE, "NOT_PUBLISHED")
    return projection(SOURCE, "HISTORICAL_RESULT", run_id=run["run_id"], source_as_of=run["updated_at"])
