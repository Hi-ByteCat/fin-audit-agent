"""单据理解的纯逻辑部分：归一化、在 OCR 行中定位、D2 交叉校验（用假模型，不需要 GPU）。"""
from finaudit.docai import normalize as N
from finaudit.docai.extract import Extractor, flatten, json_schema, locate
from finaudit.docai.schemas import SCHEMAS


def test_normalize():
    assert N.date("2026年05月11日") == N.date("2026-5-11") == "2026-05-11"
    assert N.money("¥1,280.00") == N.money("1280") == "1280.00"
    assert N.integer("5天") == "5" and N.integer("2.5") is None
    assert N.ratio("30%") == N.ratio("0.3") == "0.30"
    assert N.boolean("有") == "有" and N.boolean(False) == "无"
    assert N.equal("text", "*住宿服务*住宿费", "住宿服务住宿费")
    assert N.equal("text", "电子发票（普通发票）", "电子发票(普通发票)")
    assert not N.equal("money", None, "10.00")
    assert N.equal("longtext", "备注：此票据已完成线下核验", "备注:此票据已完成线下核验。")


LINES = [
    {"text": "发票号码：YP2600001234", "box": [100, 10, 400, 40], "score": 0.99},
    {"text": "价税合计（小写）¥1,280.00", "box": [100, 300, 500, 330], "score": 0.98},
    {"text": "开票日期：2026年05月11日", "box": [100, 50, 400, 80], "score": 0.99},
]


def test_locate_substring_and_number():
    box = locate("YP2600001234", "text", LINES)
    assert box[1] == 10 and box[0] > 100 and box[2] <= 401
    assert locate("1280.00", "money", LINES)[1] == 300
    assert locate("2026-05-11", "date", LINES)[1] == 50
    assert locate("不存在", "text", LINES) is None


class FakeOCR:
    def lines(self, path):
        return LINES


def test_d2_confidence_levels():
    ex = Extractor(vlm=None, ocr=FakeOCR())
    d1 = {"kind": "vat_invoice", "usage": [], "fields": {
        "invoice_no": {"value": "YP2600001234", "bbox": [200, 12, 390, 38]},      # 位置和文字都对：high
        "total": {"value": "1280.00", "bbox": [100, 10, 300, 40]},              # 文字对但位置错：medium
        "issue_date": {"value": "2026-05-12", "bbox": [100, 50, 400, 80]},      # 位置对但值对不上：low
        "remark": {"value": None, "bbox": None},
    }}
    out = ex.d2("x.jpg", d1=d1)["fields"]
    assert out["invoice_no"]["conf"] == "high"
    assert out["total"]["conf"] == "medium" and out["total"]["bbox"][1] == 300
    assert out["issue_date"]["conf"] == "low"
    assert out["remark"]["conf"] == "missing"


def test_flatten_and_schema():
    obj = {"invoice_no": {"value": "A1", "bbox_2d": [0, 0, 500, 100]},
           "items": [{"name": {"value": "住宿费", "bbox_2d": None}, "qty": {"value": "2", "bbox_2d": [10, 10, 20, 20]},
                      "amount": {"value": None, "bbox_2d": None}, "tax": {"value": "1", "bbox_2d": None}}]}
    f = flatten("vat_invoice", obj, (1000, 2000))
    assert f["invoice_no"] == {"value": "A1", "bbox": [0, 0, 501, 201]}
    assert f["items.0.qty"]["value"] == "2" and f["items.0.amount"]["value"] is None
    assert f["total"]["value"] is None
    for kind in SCHEMAS:
        s = json_schema(kind, True)
        assert set(s["required"]) == set(SCHEMAS[kind]["fields"]) | set(SCHEMAS[kind].get("lists", {}))
