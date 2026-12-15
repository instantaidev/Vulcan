"""Warehouse build with a fake warehouse: no network, no credentials."""

import pytest

from app.pipeline import build as b
from app.pipeline import cli
from app.pipeline.settings import PipelineSettings, SettingsError
from app.planning import config as pc

ENV = {"BQ_PROJECT": "proj", "BQ_LOCATION": "asia-south1", "BQ_RAW_DATASET": "r_qas", "BQ_CORE_DATASET": "c_qas",
       "BQ_MART_DATASET": "m_qas"}


class FakeWarehouse:
    """Records every call. `counts` = rows per staging table, `dups` = duplicate keys, `published` = current rows."""

    def __init__(self, counts=(100, 200), dups=0, published=None, departments=("MMP",), fail_on=None):
        self.calls, self.counts, self.dups = [], dict(zip(("fct_order_line", "fct_billing_line"), counts)), dups
        self.published, self.departments, self.fail_on = published or {}, departments, fail_on

    def ensure_dataset(self, ds):
        self.calls.append(("dataset", ds))

    def execute(self, sql):
        self.calls.append(("execute", sql))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("Query exceeded limit for bytes billed")

    def query(self, sql):
        self.calls.append(("query", sql))
        for t, n in self.counts.items():
            if f"{t}__staging" in sql and "COUNT(DISTINCT" in sql:
                return [{"n": n, "d": n - self.dups}]
        if "SELECT department" in sql:
            return [{"department": d} for d in self.departments]
        raise AssertionError(sql)

    def row_count(self, table):
        return self.published.get(table.split(".")[-1])

    def copy(self, src, dst):
        self.calls.append(("copy", src, dst))

    def dry_run(self, sql):
        self.calls.append(("dry_run", sql))
        return 1_000_000

    def kinds(self):
        return [c[0] for c in self.calls]

    def logs(self):
        return [c[1] for c in self.calls if c[0] == "execute" and "INSERT INTO" in c[1]]


@pytest.fixture
def st():
    return PipelineSettings.from_env(ENV)


@pytest.fixture
def cfg():
    return pc.load_file()


def test_tokens_are_rendered_per_environment(st):
    sql = st.render("select * from `{raw}.vbak` join `{core}.x` join `{mart}.y`")
    assert sql == "select * from `proj.r_qas.vbak` join `proj.c_qas.x` join `proj.m_qas.y`"
    other = PipelineSettings.from_env({**ENV, "BQ_RAW_DATASET": "r_prd"})
    assert "proj.r_prd.vbak" in other.render("`{raw}.vbak`")


def test_shipped_sql_uses_tokens_only():
    for f in sorted(b.SQL_DIR.glob("*.sql")):
        text = f.read_text()
        assert "glossy-grin" not in text and "vulcan_sap" not in text, f.name
        assert "{raw}" in text or "{core}" in text, f.name


@pytest.mark.parametrize("missing", ["BQ_PROJECT", "BQ_MART_DATASET"])
def test_missing_setting_is_named(missing):
    env = {k: v for k, v in ENV.items() if k != missing}
    with pytest.raises(SettingsError, match=missing):
        PipelineSettings.from_env(env)


def test_cli_exits_2_and_creates_nothing_without_settings(monkeypatch, capsys):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    wh = FakeWarehouse()
    assert cli.cmd_build(None, wh) == 2 and wh.calls == []
    assert "BQ_PROJECT" in capsys.readouterr().err


def test_bytes_cap_default_and_override():
    assert PipelineSettings.from_env(ENV).max_bytes == 5 * 1024**3
    assert PipelineSettings.from_env({**ENV, "BQ_MAX_BYTES_BILLED": "1000"}).max_bytes == 1000
    with pytest.raises(SettingsError):
        PipelineSettings.from_env({**ENV, "BQ_MAX_BYTES_BILLED": "lots"})


def test_successful_build_runs_steps_in_order(st, cfg):
    wh = FakeWarehouse()
    r = b.build(wh, st, cfg)
    assert r.steps == ["datasets", "dim_department", "staging fct_order_line", "staging fct_billing_line", "checks",
                       "publish fct_order_line", "publish fct_billing_line", "view 30_v_order_lines.sql",
                       "view 40_v_sales_daily.sql", "view 50_v_billing_items.sql", "refresh_log"]
    assert (r.order_rows, r.billing_rows) == (100, 200)
    copies = [c for c in wh.calls if c[0] == "copy"]
    assert copies == [("copy", "c_qas.fct_order_line__staging", "c_qas.fct_order_line"),
                      ("copy", "c_qas.fct_billing_line__staging", "c_qas.fct_billing_line")]
    assert "'success'" in wh.logs()[-1] and ", 100, 200, NULL)" in wh.logs()[-1].replace("CAST(NULL AS STRING)", "NULL")
    dim = next(c[1] for c in wh.calls if c[0] == "execute" and "dim_department" in c[1] and "UNNEST" in c[1])
    assert "'MMP' AS department, 'MMP' AS mrp_controller, CAST(NULL AS STRING) AS division_code" in dim


@pytest.mark.parametrize("kwargs,check", [
    (dict(dups=3), "fct_order_line keys are unique"),
    (dict(counts=(0, 5)), "fct_order_line has rows"),
    (dict(published={"fct_order_line": 1000}), "fct_order_line row count"),
    (dict(departments=()), "mapped departments have lines"),
])
def test_failed_check_publishes_nothing_and_records_the_failure(st, cfg, kwargs, check):
    wh = FakeWarehouse(**kwargs)
    with pytest.raises(b.BuildError) as e:
        b.build(wh, st, cfg)
    assert e.value.check == check
    assert "copy" not in wh.kinds()
    assert not any("CREATE OR REPLACE VIEW" in c[1] for c in wh.calls if c[0] == "execute")
    assert len(wh.logs()) == 1 and "'failed'" in wh.logs()[0] and check in wh.logs()[0]


def test_bytes_limit_rejection_stops_before_publication(st, cfg):
    wh = FakeWarehouse(fail_on="fct_billing_line__staging")
    with pytest.raises(RuntimeError, match="bytes billed"):
        b.build(wh, st, cfg)
    assert "copy" not in wh.kinds() and "'failed'" in wh.logs()[0]


def test_cli_returns_1_on_failed_check_and_names_it(st, cfg, monkeypatch, capsys):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    assert cli.cmd_build(None, FakeWarehouse(dups=1)) == 1
    err = capsys.readouterr().err
    assert "fct_order_line keys are unique" in err and "unchanged" in err
    assert cli.cmd_build(None, FakeWarehouse()) == 0


def test_a_new_department_is_one_config_entry(st, cfg):
    import dataclasses
    gears = dataclasses.replace(cfg, department_map=cfg.department_map + (pc.DepartmentRule("GEARS", ("GRS", "GRT"), ("MD",)),))
    sql = b.dim_department_sql(st, gears)
    assert "'GEARS' AS department, 'GRS' AS mrp_controller, 'MD' AS division_code" in sql and "'GRT'" in sql
    wh = FakeWarehouse(departments=("MMP", "GEARS"))
    assert "GEARS" not in b.build(wh, st, gears).empty_departments  # no SQL file or code change: only the mapping differs
    assert "GEARS" in b.build(FakeWarehouse(departments=("MMP",)), st, gears).empty_departments  # reported, not fatal


def test_string_literals_are_escaped():
    assert b._q("O'Brien\\") == "'O\\'Brien\\\\'"


def test_department_without_lines_is_reported_not_fatal(st, cfg):
    wh = FakeWarehouse(departments=("MMP", "IGS"))
    r = b.build(wh, st, cfg)
    assert "copy" in wh.kinds() and "BHT" in r.empty_departments and "MMP" not in r.empty_departments


def test_dry_run_validates_every_statement_and_changes_nothing(st, cfg):
    wh = FakeWarehouse()
    steps = b.dry_run(wh, st, cfg)
    assert [s for s, _ in steps] == ["dim_department", "staging fct_order_line", "staging fct_billing_line",
                                     "view 30_v_order_lines.sql", "view 40_v_sales_daily.sql", "view 50_v_billing_items.sql"]
    assert set(wh.kinds()) == {"dry_run"}


def test_cli_dry_run_and_summary(monkeypatch, capsys, st):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)

    class Args:
        dry_run = True

    wh = FakeWarehouse()
    assert cli.cmd_build(Args(), wh) == 0 and set(wh.kinds()) == {"dry_run"}
    assert "Nothing was changed" in capsys.readouterr().out

    class SummaryWh(FakeWarehouse):
        def query(self, sql):
            return [{"department": "MMP", "lines": 1176, "open_lines": 291, "open_value_cr": 12.5}]

    assert cli.cmd_summary(None, SummaryWh()) == 0
    out = capsys.readouterr().out
    assert "MMP" in out and "1176" in out and "no lines" in out  # unmapped-in-data departments are listed too


def test_cli_explains_expired_credentials(monkeypatch, capsys):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)

    class RefreshError(Exception):
        pass

    class Broken(FakeWarehouse):
        def dry_run(self, sql):
            raise RefreshError("Reauthentication failed")

    class Args:
        dry_run = True

    assert cli.cmd_build(Args(), Broken()) == 1
    assert "gcloud auth application-default login" in capsys.readouterr().err


def test_order_lines_keep_the_earlier_selection_with_the_r1_fields():
    sql = (b.SQL_DIR / "10_fct_order_line.sql").read_text()
    for kept in ("to_num(e.wmeng) > 0", "p.abgru = ''", "h.vbtyp IN ('C', 'I')", "e.ettyp IN ('CP', 'CN', 'CD')"):
        assert kept in sql, kept  # the earlier row selection, until the client confirms ZSO R1's
    assert "WHERE u.gbsta" not in sql  # completed lines stay, for the history pages
    assert "CASE WHEN u.gbsta = 'C' THEN 0" in sql  # ...with nothing open
    assert "m.matnr = p.matnr AND m.werks = p.werks" in sql and "LEFT JOIN mara_1 ma ON" in sql  # MARA deduplicated
    assert "rd.bwkey = p.werks" in sql and "WHERE sobkz = 'E'" in sql  # Ready Qty: the item's own sales order stock
    assert "parvw IN ('WE', 'ZE')" in sql and "kschl IN ('ZP&F', 'ZCOM', 'EK02', 'ZZFP')" in sql
    view = (b.SQL_DIR / "30_v_order_lines.sql").read_text()
    assert "f.sap_overall_status <> 'C' OR f.last_billing_date >= w.fy_start" in view
    assert "IF(l.sap_overall_status = 'C', l.last_billing_date, NULL) AS dispatch_date" in sql


def test_allow_shrink_publishes_a_deliberately_smaller_build(st, cfg):
    with pytest.raises(b.BuildError):
        b.build(FakeWarehouse(published={"fct_order_line": 1000}), st, cfg)
    wh = FakeWarehouse(published={"fct_order_line": 1000})
    b.build(wh, st, cfg, allow_shrink=True)
    assert "copy" in wh.kinds()


def test_service_materials_get_our_own_controller_in_orders_and_invoices():
    """Client, 1 Dec 2026: SMSERVICE and SGSERVICE belong to the SER department (SAP has no MRP controller for them)."""
    from app.pipeline import build
    from app.pipeline.settings import PipelineSettings
    from app.planning.config import get as planning_config
    cfg = planning_config()
    assert cfg.material_controller_map == {m: "SER" for m in ("SMSERVICE", "SGSERVICE", "SUSERVICE", "SPSERVICE", "SDSERVICE", "SERVICE")}
    assert ("SER", "SER", None) in build.department_rows(cfg)
    sub = build.material_controllers_sql(cfg)
    assert "STRUCT('SGSERVICE' AS material, 'SER' AS mrp_controller)" in sub
    settings = PipelineSettings(project="p", location="asia-south1", raw="r", core="c", mart="m") \
        if "project" in PipelineSettings.__dataclass_fields__ else None
    for file in ("10_fct_order_line.sql", "20_fct_billing_line.sql"):
        text = build._read(file)
        assert "{material_controllers}" in text and "COALESCE(mc.mrp_controller, m.dispo)" in text
        if settings:
            assert "{material_controllers}" not in build.fact_sql(settings, cfg, file)
    from dataclasses import replace
    empty = build.material_controllers_sql(replace(cfg, material_controller_map={}))
    assert "LIMIT 0" in empty


def test_free_of_charge_captive_and_asset_invoices_are_not_sales():
    """Client, 1 Dec 2026: ZF25-ZF28, ZAS1 and ZAS2 are left out of the billing (sales) table only."""
    from app.pipeline import build
    from app.planning.config import get as planning_config
    cfg = planning_config()
    assert set(cfg.excluded_billing_types) == {"ZF25", "ZF26", "ZF27", "ZF28", "ZAS1", "ZAS2"}
    assert build.excluded_billing_types_sql(cfg) == "'ZAS1', 'ZAS2', 'ZF25', 'ZF26', 'ZF27', 'ZF28'"
    assert "k.fkart NOT IN ({excluded_billing_types})" in build._read("20_fct_billing_line.sql")
    assert "{excluded_billing_types}" not in build._read("10_fct_order_line.sql")  # orders still count them as billed


def test_credit_notes_reduce_sales():
    """Client, 1 Dec 2026: credit notes (VBTYP 'O', e.g. RE returns) are subtracted from sales; order lines are untouched."""
    from app.pipeline import build
    sql = build._read("20_fct_billing_line.sql")
    assert "k.vbtyp IN ('M', 'O')" in sql
    assert "IF(k.vbtyp = 'O', -1, 1) * COALESCE(b.basic_value, 0)" in sql and "IF(k.vbtyp = 'O', -1, 1) * to_num(r.netwr)" in sql
    assert "WHERE k.vbtyp = 'M' AND k.fksto = ''" in build._read("10_fct_order_line.sql")


def test_ensure_dataset_creates_only_a_missing_one():
    from types import SimpleNamespace as NS
    from google.api_core.exceptions import NotFound
    from app.pipeline.warehouse import BigQueryWarehouse

    class Client:
        def __init__(self, have):
            self.have, self.created = have, []

        def get_dataset(self, ref):
            if ref.split(".")[-1] not in self.have:
                raise NotFound("no")

        def create_dataset(self, ds, exists_ok=False):
            self.created.append(ds.dataset_id)
    settings = NS(project="p", location="asia-south1", max_bytes=1)
    c = Client({"core"})
    wh = BigQueryWarehouse(c, settings)
    wh.ensure_dataset("core")
    wh.ensure_dataset("mart")
    assert c.created == ["mart"]
