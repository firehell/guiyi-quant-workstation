from scripts.research import subing_adaptive_report59 as view


def test_charts_preserve_distinct_models_and_sources():
    html = view.accounts()
    assert view.BOOKS+'.json' in html
    assert html.count('同约全前缀中位数')==3 and html.count('同约上四分位 · 前 20 点')==3
    assert '同约上四分位 · 同约全前缀中位数' not in html


def test_explanations_include_original_and_correction():
    html = view.decisions()
    assert '批注 A25 已更正' in html and view.DECISIONS+'.json' in html
    assert html.count('<tr data-diff=')==35 and html.count('data-volume="1"')==7


def test_each_curve_refers_to_a_local_sealed_receipt():
    import json
    html = view.accounts()
    (records,_),_ = json.JSONDecoder().raw_decode(html.split('const [all,dates]=',1)[1])
    assert len(records)==6
    assert "href=\"'+r.id+'.json" in html
    for record in records:
        assert (view.acct.OUTPUT/(record['id']+'.json')).is_file()
