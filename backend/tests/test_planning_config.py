import copy

import pytest
import yaml

from app.planning import config as pc


@pytest.fixture
def doc():
    """The shipped file with a one-department map, so these tests exercise the validation rules, not today's list."""
    d = yaml.safe_load(pc.CONFIG_FILE.read_text())
    d["department_map"] = [{"department": "MMP", "mrp_controllers": ["MMP"]}]
    return d


def test_shipped_file_is_valid_and_has_the_spreadsheet_rules():
    c = pc.load_file()
    assert c.division_ids() == ["MMP", "GEARS", "MPD", "IGS", "FAB", "FDR", "TRD", "BHT", "PNB", "UNC", "DAC", "SER"]
    assert {r.department: r.mrp_controllers for r in c.department_map} == {
        **{d: (d,) for d in ("MMP", "FAB", "TRD", "BHT", "PNB", "UNC", "DAC")},
        "MPD": ("GB1",), "FDR": ("FR1",), "SER": ("SER",), "IGS": ("IGS", "GB2")}  # the client's codes, 17 Nov 2026
    assert c.grace_weeks == 1.0 and c.dispatch_tag == "SL10" and all("@" in e for e in c.notify_emails)
    assert c.reason("customer-clearance").counts is False
    assert c.reason("insufficient-customer-data").counts is False
    assert c.reason("raw-material").counts is True
    assert c.status("planned") and c.status("dispatched") is None  # system status is not editable
    assert c.sap_status_label("in-production") == "Shopfloor" and c.sap_status_label("hold") == "HOLD"
    assert c.sap_status_label("dispatched") == "Shipped"


def test_public_shape(doc):
    p = pc.parse(doc).public()
    assert {s["id"] for s in p["statuses"]} >= {"planned", "dispatched"}
    assert next(s for s in p["statuses"] if s["id"] == "dispatched")["system"] is True
    assert p["reasons"][0] == {"id": "design-hold", "label": "Design hold", "category": "design", "counts": True}


def bad(doc, mutate):
    d = copy.deepcopy(doc)
    mutate(d)
    with pytest.raises(pc.PlanningConfigError) as e:
        pc.parse(d)
    return str(e.value)


@pytest.mark.parametrize("mutate,fragment", [
    (lambda d: d["delay_reasons"][0].update(category="nope"), "delay reason 'design-hold' has category 'nope'"),
    (lambda d: d["delay_reasons"].append(dict(d["delay_reasons"][0])), "delay_reasons lists 'design-hold' twice"),
    (lambda d: d["statuses"][1].update(tone="pink"), "status 'marketing-pending' has tone 'pink'"),
    (lambda d: d["statuses"].append({"id": "dispatched", "label": "X", "tone": "green"}), "'dispatched' is reserved"),
    (lambda d: d.update(statuses=[s for s in d["statuses"] if s["id"] != "planned"]), "must include 'planned'"),
    (lambda d: d["sap_division_map"].update({"09": "NOPE"}), "unknown division 'NOPE'"),
    (lambda d: d["sap_status_map"].update({"ghost": "x"}), "unknown status 'ghost'"),
    (lambda d: d.update(delay_grace_weeks=-1), "delay_grace_weeks"),
    (lambda d: d.update(delay_grace_weeks="a week"), "delay_grace_weeks"),
    (lambda d: d.update(notify_emails=["not-an-email"]), "notify_emails"),
    (lambda d: d.update(divisions=[]), "'divisions' must be a non-empty list"),
    (lambda d: d["divisions"][0].pop("label"), "divisions[0] ('MMP') needs 'label'"),
    (lambda d: d["divisions"][0].update(id="bad id"), "id 'bad id'"),
    (lambda d: next(r for r in d["delay_reasons"] if r["id"] == "customer-clearance").update(counts_as_production_delay=True),
     "'customer-clearance' must have counts_as_production_delay: false"),
    (lambda d: d["delay_reasons"][0].update(counts_as_production_delay="yes"), "true or false"),
    (lambda d: d["department_map"].append({"department": "NOPE", "mrp_controllers": ["X"]}), "department_map[1] names unknown department 'NOPE'"),
    (lambda d: d["department_map"].append({"department": "GEARS", "mrp_controllers": ["MMP"]}), "department_map[0] and [1] both match MRP controller MMP"),
    (lambda d: d["department_map"][0].update(mrp_controllers=[]), "needs 'mrp_controllers'"),
    (lambda d: d["sap_release_status_map"].update({"ZZ": "ghost"}), "unknown status 'ghost'"),
    (lambda d: d.update(sales_value_basis="gross"), "sales_value_basis must be one of total_basic, net"),
    (lambda d: d.update(achievement_on_track_percent=120), "achievement_on_track_percent"),
    (lambda d: d.update(achievement_on_track_percent="high"), "achievement_on_track_percent"),
    (lambda d: d.update(stock_customers="0000010387"), "stock_customers"),
    (lambda d: d.update(stock_customers=[10387]), "stock_customers"),
])
def test_invalid_entries_are_named(doc, mutate, fragment):
    assert fragment in bad(doc, mutate)


def test_not_a_mapping_and_bad_files(tmp_path):
    with pytest.raises(pc.PlanningConfigError, match="mapping"):
        pc.parse([1, 2])
    with pytest.raises(pc.PlanningConfigError, match="not found"):
        pc.load_file(tmp_path / "missing.yaml")
    f = tmp_path / "x.yaml"
    f.write_text("a: [unclosed")
    with pytest.raises(pc.PlanningConfigError, match="valid YAML"):
        pc.load_file(f)


def test_department_map_and_release_map_defaults(doc):
    c = pc.parse(doc)
    assert [(r.department, r.mrp_controllers) for r in c.department_map] == [("MMP", ("MMP",))]
    # client mapping, 1 Dec 2026
    assert c.sap_release_status_map == {"CRTD": "marketing-pending", "MKT": "design-pending", "RM": "rm-released",
                                        "DGN": "process-pending", "PRC": "production-pending"}
    assert c.sales_value_basis == "total_basic" and c.status("rm-released").label == "RM RELEASED"
    # the old ids still load, but are hidden from planners
    assert c.status("rm-release").label == "RM RELEASE" and c.status("rm-release").hidden
    assert {s["id"] for s in c.public()["statuses"] if s.get("hidden")} == {"mkt-approval", "design", "process", "rm-release"}
    assert c.achievement_on_track_percent == 95.0


def test_a_second_department_needs_no_code_change(doc):
    doc["department_map"].append({"department": "GEARS", "mrp_controllers": ["GRS"]})
    doc["department_map"][0]["sap_divisions"] = ["MD"]
    assert [r.department for r in pc.parse(doc).department_map] == ["MMP", "GEARS"]


def test_same_controller_in_different_divisions_is_allowed(doc):
    doc["department_map"] = [{"department": "MMP", "mrp_controllers": ["X"], "sap_divisions": ["A"]},
                             {"department": "GEARS", "mrp_controllers": ["X"], "sap_divisions": ["B"]}]
    assert len(pc.parse(doc).department_map) == 2


def test_stock_customers_default_empty_and_are_read(doc):
    doc.pop("stock_customers", None)
    assert pc.parse(doc).stock_customers == ()
    doc["stock_customers"] = [" 0000010387 "]
    assert pc.parse(doc).stock_customers == ("0000010387",)
    assert pc.load_file().stock_customers == ("0000010387",)  # the shipped file names VULCAN STOCK
