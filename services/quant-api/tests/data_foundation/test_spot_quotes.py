from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Lock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.market import router
from app.market_data import spot_quotes


def quote_table(*rows, stamp='2026年11月20日'):
    header = f'<tr><td>{stamp} 16:30 来源：生意社</td><td>单位:元/吨</td></tr>'
    header += '<tr><th>商品</th><th>现货</th><th>最近合约</th><th>主力合约</th></tr>'
    return '<table>' + header + ''.join(
        f'<tr><td>{name}</td><td>{price}</td>' + '<td>1</td>' * 6 + '</tr>'
        for name, price in rows
    ) + '</table>'


def test_spot_table_normalizes_provider_alias_and_quote_units():
    result = spot_quotes._parse_quotes(
        quote_table(('黄金', '775.11'), ('铜', '101616.67'), ('菜籽油OI', '10474.00')),
        date(2026, 11, 22),
    )
    assert result['au'] == dict(price='775.11', date='2026-11-20', unit='元/克', instrument='黄金')
    assert result['cu']['unit'] == '元/吨'
    assert result['oi']['price'] == '10474.00'


@pytest.mark.parametrize('body', [
    '<html><script>security check</script></html>',
    quote_table(('铜', '1'), stamp='2026年11月23日'),
    quote_table(('菜籽油', '1'), ('菜籽油OI', '2')),
])
def test_spot_source_failure_never_manufactures_quotes(body):
    with pytest.raises(ValueError):
        spot_quotes._parse_quotes(body, date(2026, 11, 22))


def test_spot_api_serves_last_valid_data_and_only_one_refresh(tmp_path, monkeypatch):
    cache = tmp_path / 'spot.json'
    monkeypatch.setattr(spot_quotes, '_CACHE', cache)
    last = {'cu': dict(price='101616.67', date='2026-11-20', unit='元/吨', instrument='铜')}
    spot_quotes._save(cache, {'attempted_on': '2000-01-01', 'quotes': last})
    attempts = []
    lock = Lock()

    def unavailable(today):
        with lock:
            attempts.append(today)
        raise OSError

    monkeypatch.setattr(spot_quotes, '_query', unavailable)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: client.get('/api/v1/market/spot-quotes'), range(4)))
    assert len(attempts) == 1
    assert all(r.status_code == 200 and r.json() == {'quotes': last} for r in responses)


def test_corrupt_spot_cache_can_return_clean_unavailable(tmp_path, monkeypatch):
    cache = tmp_path / 'spot.json'
    cache.write_text('[]')
    monkeypatch.setattr(spot_quotes, '_CACHE', cache)
    monkeypatch.setattr(spot_quotes, '_query', lambda _: {})
    assert spot_quotes.daily_spot_quotes() == {}
