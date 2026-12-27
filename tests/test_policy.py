"""制度文档与 standards.yaml 一致；隐藏规则不能出现在制度文档里。"""
import re
from pathlib import Path

from finaudit.standards import load_standards

POLICY_DIR = Path(__file__).resolve().parent.parent / "corpus" / "policies"


def policy_text():
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(POLICY_DIR.glob("*.md")))


def table_rows(text, header_start):
    lines = text.splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.startswith(header_start))
    rows = []
    for ln in lines[i + 2:]:
        if not ln.startswith("|"):
            break
        rows.append([x.strip() for x in ln.strip("|").split("|")])
    return rows


def test_hotel_table_matches_yaml():
    std = load_standards()
    text = (POLICY_DIR / "02-差旅费管理细则.md").read_text(encoding="utf-8")
    rows = table_rows(text, "| 职级 | 一类城市")
    grade_of = {v: k for k, v in std["grades"].items()}
    assert len(rows) == 5
    for name, *limits in rows:
        g = grade_of[name]
        assert [int(x) for x in limits] == [std["hotel_limit"][g][t] for t in (1, 2, 3)]


def test_telecom_table_matches_yaml():
    std = load_standards()
    text = (POLICY_DIR / "01-费用报销管理办法.md").read_text(encoding="utf-8")
    grade_of = {v: k for k, v in std["grades"].items()}
    for name, limit in table_rows(text, "| 职级 | 每月限额"):
        assert int(limit) == std["telecom_monthly_limit"][grade_of[name]]


def test_city_tiers_match_yaml():
    std = load_standards()
    text = (POLICY_DIR / "02-差旅费管理细则.md").read_text(encoding="utf-8")
    for tier_name, cities in table_rows(text, "| 类别 | 城市"):
        tier = "一二三".index(tier_name[0]) + 1
        assert set(cities.split("、")) == set(std["city_tiers"][tier])


def test_scalar_standards_in_text():
    std, text = load_standards(), policy_text()
    assert f"{std['invoice_max_age_days']} 天" in text
    assert f"人均不超过 {std['entertain_per_person']} 元" in text
    assert f"每人每天 {std['meal_allowance_per_day']} 元" in text
    assert std["company"]["name"] in text and std["company"]["tax_id"] in text


def test_hidden_rules_not_in_policies():
    text = policy_text()
    for phrase in ["签到", "连号", "周末", "节假日", "早于合同", "所在城市", "明细清单", "2000"]:
        assert phrase not in text, phrase


def test_clause_ids_unique():
    ids = re.findall(r"【([A-Z]{2}-\d{2})】", policy_text())
    assert len(ids) == len(set(ids))
