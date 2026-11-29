"""Site selection for the labelled benchmark (scripts/select_label_sites.py). No network."""
import importlib.util
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("select_label_sites", ROOT / "scripts" / "select_label_sites.py")
sel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sel)


def test_brand_groups_country_sites_and_subdomains():
    assert sel.brand("abilene.craigslist.org") == "craigslist"
    assert sel.brand("https://articulo.mercadolibre.com.ar/x") == "mercadolibre"
    assert sel.brand("www.amazon.co.uk") == sel.brand("amazon.de") == "amazon"
    assert sel.brand("11st.co.kr") == "11st" and sel.brand("7net.omni7.jp") == "omni7"
    assert sel.brand("7-eleven.com") == "7-eleven"


def test_limit_per_brand_keeps_order():
    urls = ["a.craigslist.org", "amazon.de", "b.craigslist.org", "c.craigslist.org", "amazon.fr", "6pm.com"]
    assert sel.limit_per_brand(urls, 2) == ["a.craigslist.org", "amazon.de", "b.craigslist.org", "amazon.fr", "6pm.com"]


def test_bucket_priority():
    ok = {"has_terms": True, "has_contact": True, "refund_text_found": True, "delivery_text_found": True}
    assert sel.bucket_of(ok) == "ordinary"
    assert sel.bucket_of({**ok, "restricted_hits": "tobacco:3", "has_terms": False}) == "restricted_keywords"
    assert sel.bucket_of({**ok, "domain_age_days": 90, "young_days": 180}) == "young_domain"
    assert sel.bucket_of({**ok, "domain_age_days": 900, "young_days": 180}) == "ordinary"
    assert sel.bucket_of({**ok, "has_contact": False, "refund_text_found": False}) == "no_contact"
    assert sel.bucket_of({**ok, "delivery_text_found": False}) == "no_delivery_text"


def cands(counts, forced=()):
    out = []
    for b, k in counts.items():
        out += [{"url": f"{b}{i}.test", "bucket": b, "forced": f"{b}{i}.test" in forced} for i in range(k)]
    return out


def test_choose_reserves_room_for_risky_buckets():
    pool = cands({"ordinary": 200, "no_terms": 30, "restricted_keywords": 4, "no_contact": 12})
    chosen = sel.choose(pool, 100, 0.10, random.Random(1))
    c = Counter(x["bucket"] for x in chosen)
    assert len(chosen) == 100
    assert c["restricted_keywords"] == 4 and c["no_terms"] == 10 and c["no_contact"] == 10
    assert c["ordinary"] == 76


def test_choose_fills_with_risky_when_ordinary_runs_out_and_keeps_forced():
    pool = cands({"ordinary": 5, "no_terms": 40}, forced={"no_terms39.test"})
    chosen = sel.choose(pool, 30, 0.10, random.Random(1))
    assert len(chosen) == 30 and "no_terms39.test" in {x["url"] for x in chosen}


def test_split_is_stratified_and_double_check_spans_buckets():
    chosen = cands({"ordinary": 60, "no_terms": 15, "restricted_keywords": 15, "no_contact": 15})
    dev, test, double = sel.split(chosen, 1 / 3, 25, random.Random(2))
    assert len(dev) + len(test) == 105 and not ({x["url"] for x in dev} & {x["url"] for x in test})
    assert Counter(x["bucket"] for x in test) == {"ordinary": 20, "no_terms": 5, "restricted_keywords": 5, "no_contact": 5}
    assert len(double) == 25 and {x["url"] for x in double} <= {x["url"] for x in dev}
    assert len({x["bucket"] for x in double}) == 4


def test_agreement_per_column():
    a = [{"url": "x", "decision": "HUMAN_REVIEW", "mcc": "5661", "missing_contact_info": "false"},
         {"url": "y", "decision": "no_human_review", "mcc": "5691.0", "missing_contact_info": "TRUE"},
         {"url": "only_a", "decision": "HUMAN_REVIEW"}]
    b = [{"url": "x", "decision": "human_review", "mcc": "5691", "missing_contact_info": "false"},
         {"url": "y", "decision": "NO_HUMAN_REVIEW", "mcc": "5691", "missing_contact_info": ""}]
    r = sel.agreement(a, b)
    assert r["shared_sites"] == 2
    assert r["columns"]["decision"]["agreement"] == 1.0
    assert r["columns"]["mcc"] == {"compared": 2, "agreement": 0.5, "disagree": ["x: 5661 vs 5691"]}
    assert r["columns"]["missing_contact_info"]["compared"] == 1                 # empty cells are not compared


def test_label_files_use_the_template_columns(tmp_path):
    cols = sel._template_columns()
    assert cols[0] == "url" and "decision" in cols and "ambiguous_refund_policy" in cols
    sel._write(tmp_path / "l.csv", [{"url": "a.test", "bucket": "ordinary"}], cols)
    lines = (tmp_path / "l.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(cols) and lines[1].startswith("a.test,") and "ordinary" not in lines[1]
