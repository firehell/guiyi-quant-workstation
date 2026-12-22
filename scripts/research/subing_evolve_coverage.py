"""Reconstruct only the exact files of the historical native snapshot. Never update a live bundle."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from shutil import copyfileobj

from app.backtest_center import plus_inputs as native
from app.backtest_center.plus_bundle_access import bundle_access
from scripts.research import subing_evolve_inputs as index
from scripts.research.subing_course_market import check


# Plus initializes reference stores even for futures-only accounts. Use the same
# ancillary stores as the archived base, without opening any additional minutes.
STORES = {
    'convertible_instruments.pkl': '45b56379d6f0472eb73e5b1713e60446679b3bbf3a17d4a0fc298be4d23a7175',
    'dividends.h5': '53c8831a0a5228fe87e2f42506b7a893557e07faaa3d608ae78ff254cb1cbe45',
    'ex_cum_factor.h5': 'ee108ee29518fbf97961f45fc6ed17f421da37af99718cd81271ec02305cc05d',
    'fund_instruments.pkl': 'c1547644004311551d8c37708169ec842b571966fced7f9836625a11839d92b1',
    'funds.h5': 'f3b0e71f111c3e8f622157d746d04d51bfe651f3a1d75224232844e101adaba6',
    'indexes.h5': '5988e000828846f34258ca304ec998554b2375062997f9bce3961349e1485fe9',
    'option_instruments.pkl': 'a59876055c891a6c3e5f10cc7577814fb63e48f7dd70f9f92c376c6b097a512b',
    'share_transformation.json': 'b1c1c22e85b46ad83520d1df34582908425d2c3a1b724196da935f238e40e6ad',
    'split_factor.h5': 'fd4549f79759a872025002598eee0f4570506a8c906bd734cf2e7ecb1f022cd4',
    'spot_instruments.pkl': 'f7804f4dfb308d9d146ab2c20d188049cfd968ebcb84b5fbdd936fccb5004086',
    'st_stock_days.h5': 'd9554a8755e21b05160b831cb373a3cedddd2aca1cfc190adf4ed83e051f4d17',
    'stocks.h5': '64af79da8c5060dd84ce5e696525c2023999ec0e88ed691e2825dcebb51c6c15',
    'suspended_days.h5': 'd043377b3e355b16b71df95466ea10fd0318026ca3efd187d7fd44753205367e',
}


def restore(root, filename, expected, sources):
    dest = root / filename
    check(not Path(filename).is_absolute() and dest.is_relative_to(root) and '..' not in Path(filename).parts and dest.resolve() == dest, 'BUNDLE_PATH')
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        source = next((path for folder in sources if (path := folder / filename).is_file()
                       and path == path.resolve() and native._hash(path) == expected), None)
        check(source is not None, 'UNAVAILABLE_NATIVE_FILE_' + Path(filename).name)
        with NamedTemporaryFile(dir=dest.parent) as f, source.open('rb') as src:
            copyfileobj(src, f)
            f.flush()
            check(native._hash(Path(f.name)) == expected, 'BUNDLE_CHANGED')
            try:
                dest.hardlink_to(f.name)
            except FileExistsError:
                pass
    check(dest.is_file() and dest.resolve() == dest and native._hash(dest) == expected, 'NATIVE_FILE_PIN')


@contextmanager
def exact(product, current):
    rank, _, origin, _ = index.verified(product)
    prior = index.forward.bundle_for(product, current)
    root = index.DATA / 'native' / 'bundle'
    check(root == root.resolve() and current == current.resolve() and prior == prior.resolve(), 'BUNDLE_ROOT')
    files = origin['data_files']
    with bundle_access(prior), bundle_access(current):
        for name, pin in STORES.items():
            restore(root, name, pin, [prior])
        for name in native.BASE_FILES:
            restore(root, name, files[name], [prior, current])
        for c in sorted({r['contract'] for r in rank}):
            name = c + '.h5'
            restore(root, 'h5/future/' + name, files[name], [current, prior])
    with bundle_access(root):
        yield root
