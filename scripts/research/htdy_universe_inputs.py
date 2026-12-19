"""Build an isolated Plus input replica; no edits to any registered historical pack."""

from pathlib import Path
from contextlib import ExitStack
from tempfile import TemporaryDirectory
import json
import os
import shutil
import re
from htdy_universe import ROOT, OUT, SOURCE, scope, read, check


def build():
    from app.backtest_center.plus_bundle_access import bundle_access
    from app.api.workstation_settings import PROFILE, profile
    from app.runtime_handover import runtime_directory
    from app.research_center.htdy_portfolios import frozen_bundle

    source = Path(
        profile(runtime_directory() / PROFILE)[0]["GUIYI_BACKTEST_PLUS_BUNDLE"]
    )
    replay = OUT / "inputs"
    OUT.mkdir(exist_ok=True, parents=True)
    check(OUT.resolve() == OUT, "OUTPUT_INVALID")
    if replay.exists():
        check(
            replay.resolve() == replay and (replay / "bundle").is_dir(),
            "BUNDLE_INCOMPLETE",
        )
        return
    frozen = frozen_bundle(ROOT / "output")
    products, _, gaps = scope()
    contracts = set()
    for p in products:
        if p not in gaps:
            contracts.update(
                r["contract"]
                for r in json.loads(read(SOURCE / (p + ".json")))["payload"]["segments"]
            )
    check(all(re.fullmatch("[A-Z]{1,2}[0-9]{4}", c) for c in contracts), "BAD_CONTRACT")
    terms = source.parent / "historical-terms-2023-2026-v2"
    with ExitStack() as stack:
        for path in (source, frozen):
            stack.enter_context(bundle_access(path))
        tmp = Path(stack.enter_context(TemporaryDirectory(dir=OUT)))
        for path in (terms, frozen):
            check(
                path.resolve() == path
                and not any(item.is_symlink() for item in path.rglob("*")),
                "UNSAFE_INPUT",
            )
            shutil.copytree(path, tmp / path.name)
        for c in sorted(contracts):
            target = tmp / "bundle/h5/future" / (c + ".h5")
            if target.exists():
                continue
            src = source / "h5/future" / (c + ".h5")
            check(src.resolve() == src, "UNSAFE_INPUT")
            shutil.copyfile(src, target)
        os.rename(tmp, replay)
    print(
        "staged", len(contracts), "contracts; verify every input slice before admission"
    )
