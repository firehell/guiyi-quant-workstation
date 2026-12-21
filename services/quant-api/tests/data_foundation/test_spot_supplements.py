from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from app.market_data import spot_supplements as s


def test_food_scope_and_ambiguous_day():
    header = "<tr><td></td><td>品名</td><td>规格</td><td>价格</td><td>报价日期</td><td>趋势</td></tr>"
    row = "<tr><td></td><td>苹果</td><td></td><td>7.0元<em>/公斤</em></td><td>2026-12-21</td><td></td></tr>"
    page = ("<title>山东威海市农副产品批发市场</title><div><span>该市场产品报价行情</span></div>"
            "<div><table>" + header + row + "</table></div><table>" + row.replace("7.0", "9.9") + "</table>")
    assert s._food("ap", page)[:3] == (date(2026, 12, 21), "7.0", "元/公斤")
    with pytest.raises(ValueError):
        s._food("ap", page.replace("威海", "其他"))
    with pytest.raises(ValueError):
        s._food("ap", page.replace(row, row * 2))


def test_mysteel_requires_named_cash_series_and_uses_board_date():
    html = ('<dl class="top-today-price"><dt><p>2026-12-19</p></dt>'
            '<li code="ID01862248"><strong class="price-name">花生：采购价格：山东（日）</strong>'
            '<span class="today-price">7699</span></li></dl>')
    assert s._steel("pk", html)[:2] == (date(2026, 12, 19), "7699")
    with pytest.raises(ValueError):
        s._steel("pk", html.replace("采购价格", "期货价格"))
    with pytest.raises(ValueError):
        s._steel("ao", html)


def test_freight_only_current_europe_index():
    html = ("上海出口集装箱结算运价指数<table><tr><th>航线</th><th>单位</th><th>本期2026-12-21</th><th>变化</th></tr>"
            "<tr><td>欧洲航线（基本港）Europe (Base port)</td><td>点</td><td>2900.68</td><td>16.2</td></tr></table>")
    assert s._freight(html)[:3] == (date(2026, 12, 21), "2900.68", "点")
    with pytest.raises(ValueError):
        s._freight(html.replace("欧洲", "美西"))


def test_oman_spot_keeps_observation_date_across_year_boundary(monkeypatch):
    links = '<a href="/html/xyzx/20270104/10506.html">中国原油综合进口到岸价格指数为178.41点</a>'
    def read(url):
        assert url == "https://www.shpgx.com/html/xyzx/20270104/10506.html"
        return "时间：2027-01-04 来源：上海石油天然气交易中心 现货市场，12月31日，迪拜原油价格79.34美元/桶；阿曼原油价格79.51美元/桶。"
    monkeypatch.setattr(s, "_read", read)
    assert s._oil(links, date(2027, 1, 5))[:3] == (date(2026, 12, 31), "79.51", "美元/桶")
    with pytest.raises(ValueError):
        s._oil(links.replace('/html/', 'https://invalid.example/html/'), date(2027, 1, 5))


def test_cache_coalesces_readers_and_isolates_missing_series(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "_CACHE", tmp_path / "spot.json")
    calls = []
    def fetch(key, today):
        calls.append(key)
        return None if key == "sc" else {"code": key, "date": today.isoformat()}
    monkeypatch.setattr(s, "_fetch", fetch)
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda _: s.supplementary_quotes(), range(3)))
    assert sorted(calls) == sorted(s._URLS)
    assert all(set(q) == set(s._URLS) - {"sc"} for q in results)
    import json
    state = json.loads(s._CACHE.read_text())
    state["retry_after"] = 0
    s._save(s._CACHE, state)
    calls.clear()
    s.supplementary_quotes()
    s.supplementary_quotes()
    assert calls == ["sc"]
