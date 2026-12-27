"""每种违规都能单独注入，并且只命中它自己；合规样本和"看似违规其实合规"的样本判为通过。"""
import datetime as dt
import random

import pytest

from datagen import oracle
from datagen.amounts import yuan_upper
from datagen.claims import HIDDEN_CODES, WRITTEN_CODES, ClaimGen
from datagen.world import build_world

SUBMIT = dt.date(2026, 5, 20)


@pytest.fixture(scope="module")
def gen():
    rng = random.Random(11)
    return ClaimGen(build_world(rng), rng)


CASES = [(st, code) for st, codes in WRITTEN_CODES.items() for code in codes if code != "C_DUPLICATE"]
CASES += [(st, code) for st, code in HIDDEN_CODES.items()]


@pytest.mark.parametrize("subtype,code", CASES)
def test_single_violation(gen, subtype, code):
    c = gen.generate(subtype, {code}, SUBMIT)
    assert c is not None
    assert [v["code"] for v in c["violations"]] == [code]
    expected = (oracle.WRITTEN.get(code) or oracle.HIDDEN[code])[0]
    assert c["expected_outcome"] == expected


@pytest.mark.parametrize("subtype", list(WRITTEN_CODES))
def test_clean(gen, subtype):
    c = gen.generate(subtype, set(), SUBMIT)
    assert c["violations"] == [] and c["expected_outcome"] == "approve"
    assert abs(c["total"] - sum(l["amount"] for l in c["lines"])) < 0.005


@pytest.mark.parametrize("subtype", ["travel", "office", "entertain"])
def test_tricky_clean(gen, subtype):
    c = gen.generate(subtype, set(), SUBMIT, tricky=True)
    assert c["tricky"] and c["expected_outcome"] == "approve"


def test_duplicate_detected(gen):
    hist = gen.generate("taxi", set(), dt.date(2025, 12, 1))
    gen.w.registry.update(hist["registry"])
    gen.w.history_invoice_nos.update(hist["registry"])
    src = dict(emp_no=hist["employee_no"], att=hist["attachments"][0])
    c = gen.generate("taxi", {"C_DUPLICATE"}, dt.date(2026, 1, 20), dup_source=src)
    assert [v["code"] for v in c["violations"]] == ["C_DUPLICATE"]


def test_reject_beats_materials(gen):
    c = gen.generate("travel", {"T_MISSING_FOLIO", "T_TRANSPORT_CLASS"}, SUBMIT)
    assert c is not None and c["expected_outcome"] == "reject"


@pytest.mark.parametrize("x,s", [(1280, "壹仟贰佰捌拾圆整"), (10050, "壹万零伍拾圆整"), (100000, "壹拾万圆整"),
                                 (73500, "柒万叁仟伍佰圆整"), (35.5, "叁拾伍圆伍角"), (1001.05, "壹仟零壹圆零伍分"),
                                 (2050, "贰仟零伍拾圆整")])
def test_yuan_upper(x, s):
    assert yuan_upper(x) == s
