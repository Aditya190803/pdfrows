import json

import pytest

import pdfrows
from pdfrows import Template, TemplateStore


def test_store_ignores_broken_files(store, samples):
    t = pdfrows.detect_table(samples["dir"] / "invoice.pdf")
    store.save(Template.from_mapping("Inv", t, {"Item": "Item"}))
    (store.path / "broken.json").write_text("{not json")
    (store.path / "partial.json").write_text(json.dumps({"name": "x"}))
    assert [x.name for x in store.all()] == ["Inv"]


def test_store_name_clash(store, samples):
    t = pdfrows.detect_table(samples["dir"] / "invoice.pdf")
    store.save(Template.from_mapping("My/Bank", t, {"Item": "Item"}))
    with pytest.raises(ValueError, match="clashes"):
        store.save(Template.from_mapping("My Bank", t, {"Item": "Item"}))
    store.save(Template.from_mapping("my/bank", t, {"Amount": "Amount"}))   # same name: update
    assert store.get("My/Bank").fields == ["Amount"]


def test_old_template_format_loads(store):
    store.path.mkdir(parents=True)
    old = {"name": "Old", "fields": ["A"], "columns": [{"label": "A", "xc": 0.1, "field": "A"}],
           "signature": [{"label": "A", "xc": 0.1}], "required": [], "times_used": 3}
    (store.path / "Old.json").write_text(json.dumps(old))
    t = store.get("Old")
    assert t.types == {} and t.times_used == 3


def test_template_validation(samples):
    t = pdfrows.detect_table(samples["dir"] / "invoice.pdf")
    with pytest.raises(ValueError, match="unique"):
        Template.from_assign("x", t, ["A", "a"], ["A", None, None, None, None])
    with pytest.raises(ValueError, match="at least one"):
        Template.from_assign("x", t, ["A"], [None] * 5)
    with pytest.raises(ValueError, match="both"):
        Template.from_mapping("x", t, {"A": "Item", "B": "Item"})
    with pytest.raises(ValueError, match="1-100"):
        Template.from_mapping(" ", t, {"A": "Item"})
    with pytest.raises(ValueError, match="out of range"):
        Template.from_mapping("x", t, {"A": 9})


def test_store_save_is_atomic_and_clean(store, samples):
    t = pdfrows.detect_table(samples["dir"] / "invoice.pdf")
    store.save(Template.from_mapping("Inv", t, {"Item": "Item"}))
    assert sorted(p.name for p in store.path.iterdir()) == ["Inv.json"]


def test_default_store_follows_pdfrows_home(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    assert TemplateStore().path == tmp_path / "templates"
