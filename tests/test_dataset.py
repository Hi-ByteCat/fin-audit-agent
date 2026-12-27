"""检查已构建的数据集（需要先运行 python -m datagen.build）。"""
import json
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finaudit import db

DATA = Path(__file__).resolve().parent.parent / "data"
pytestmark = pytest.mark.skipif(not (DATA / "dataset" / "labels.jsonl").exists(), reason="数据集尚未构建")


def jsonl(name):
    with open(DATA / "dataset" / name, encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def test_labels_and_db_agree():
    labels = jsonl("labels.jsonl")
    engine = db.make_engine(str(DATA / "finaudit.db"))
    with Session(engine) as s:
        rows = s.execute(select(db.Claim.claim_no, db.Claim.status).where(db.Claim.is_history.is_(False))).all()
        assert {r[0] for r in rows} == {l["claim_no"] for l in labels}
        assert all(r[1] == "submitted" for r in rows)
        hist = s.scalar(select(func.count()).select_from(db.Claim).where(db.Claim.is_history.is_(True)))
        assert hist > 0
        cols = {c.name for c in db.Claim.__table__.columns}
        assert not cols & {"expected_outcome", "violations", "labels"}


def test_split_and_order():
    labels = jsonl("labels.jsonl")
    stream = [l for l in labels if l["split"] == "stream"]
    test = [l for l in labels if l["split"] == "test"]
    assert len(test) > 100 and len(stream) > 300
    assert sorted(l["order"] for l in stream) == list(range(1, len(stream) + 1))
    assert all(l["order"] is None for l in test)
    assert {l["expected_outcome"] for l in test} == {"approve", "reject", "request_materials"}


def test_images_and_boxes():
    atts = jsonl("attachments_truth.jsonl")
    for a in atts[:: max(1, len(atts) // 200)]:
        img = Image.open(DATA / "dataset" / "images" / f"{a['att_no']}.jpg")
        assert list(img.size) == a["size"]
        w, h = img.size
        for name, f in a["fields"].items():
            x0, y0, x1, y1 = f["bbox"]
            assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h, (a["att_no"], name)


def test_db_attachments_exist():
    engine = db.make_engine(str(DATA / "finaudit.db"))
    with Session(engine) as s:
        paths = s.scalars(select(db.Attachment.file_path)).all()
    assert paths and all((DATA / p).exists() for p in paths)
