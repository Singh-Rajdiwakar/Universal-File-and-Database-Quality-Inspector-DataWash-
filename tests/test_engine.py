import pandas as pd
import pytest

from datawash.engine import METHODS, Settings, infer_schema, inspect, parse_date
from datawash.files import read_table
from datawash.repair import Plan, repair


def csv(content):
    return read_table(content.encode(), "sample.csv", sep=",")


def test_missing_tokens_are_configurable_and_ids_keep_zeros():
    d = csv("order_id,area\n0001,NA\n0002, null \n0003,   \n")
    assert d.at[1, "order_id"] == "0001"
    assert inspect(d).counts["Missing values"] == 1
    assert inspect(d, cfg=Settings(nulls=("NA", "NULL"))).counts["Missing values"] == 3


def test_identifiers_not_measured():
    d = csv("customer_id,zip\n0012,380008\n0041,380011\n")
    assert infer_schema(d) == {"customer_id": "text", "zip": "text"}


def test_schema_missing_added_and_type_shift():
    d = csv("Amount,discount\nhigh,3\nlow,4\n")
    r = inspect(d, {"Amount": "number", "tax": "integer"})
    assert set(r.drift.Change) == {"Missing", "Unexpected", "Type shift"}
    assert r.counts["Type errors"] == 2


def test_valid_types_and_dates():
    d = csv(
        "a,b,c,d,e,f\n1,1.52,yes,app@example.org,29/02/2024,2026-01-03T14:18:22\n1.2,inf,X,bad@,29/02/2025,32/03/2024 12:22\n"
    )
    rules = dict(zip(d.columns, ["integer", "number", "boolean", "email", "date", "datetime"]))
    r = inspect(d, rules)
    assert r.counts["Invalid dates"] == 2 and r.counts["Type errors"] == 4
    assert r.flagged == 1 and len(r.drift) == 3
    assert r.score == 45.0  # 50% clean rows times (1 - 0.2 * 3/6).


def test_local_date_convention():
    value = pd.Series(["04/02/2026"])
    assert parse_date(value).iloc[0].month == 2
    assert parse_date(value, False).iloc[0].month == 4


def test_key_conflicts_are_not_deleted_as_duplicates():
    d = csv("order_id,item\n001,A\n001,B\n001,A\n,B\n")
    r = inspect(d, cfg=Settings(keys=("order_id",)))
    assert r.counts["Duplicate rows"] == 1 and r.counts["Key conflicts"] == 2
    p = repair(d, r, Plan(deduplicate=True))
    assert p.frame.index.tolist() == [1, 2, 4]
    assert p.report.counts["Key conflicts"] == 2


def test_nonstandard_column_names_never_become_sql():
    d = csv("order no,record_no,select,price (₹),__index_level_0__\n1,X,y,6,2\n1,X,y,6,2\n")
    assert inspect(d).counts["Duplicate rows"] == 1


@pytest.mark.parametrize("method", METHODS)
def test_anomaly_methods(method):
    d = csv("amount\n" + "\n".join(map(str, list(range(1, 101)) + [9999])))
    r = inspect(d, cfg=Settings(method=method))
    assert r.counts["Outliers"] == (0 if method == "Off" else 1)
    assert inspect(d, cfg=Settings(skip_outliers=("amount",))).counts["Outliers"] == 0


def test_clean_and_zero_iqr_files():
    d = csv("id,price\n" + "\n".join(f"{i},1" for i in range(15)))
    r = inspect(d)
    assert r.score == 100 and r.issues.empty and not r.reference
    assert repair(d, r, Plan()).log.empty


def test_manual_correction_and_invalid_dates_survive_automatic_fixes():
    d = csv("day,x\n2025-02-29, 1\n06/02/2026,2\n")
    r = inspect(d, {"day": "date", "x": "integer"})
    p = repair(d, r, Plan(trim=True, dates=True))
    assert p.frame.at[1, "day"] == "2025-02-29"
    assert p.frame.at[2, "day"] == "2026-02-06"
    q = repair(d, r, Plan(edits=[(1, "day", "2025-02-28")]))
    assert q.report.score == 100 and q.log.iloc[0].Action == "Manual edit"


def test_median_skips_bad_cells_and_lower_middle_for_integers():
    d = csv("id,qty,price\n1,1,1.2\n2,2,1.5\n3,,\n4,two,bad\n")
    r = inspect(d, {"id": "text", "qty": "integer", "price": "number"})
    p = repair(d, r, Plan(medians=["qty", "price"]))
    assert p.frame.at[3, "qty"] == "1" and p.frame.at[3, "price"] == "1.35"
    assert p.report.counts["Type errors"] == 2


def test_no_median_for_all_empty_column():
    d = csv("id,x\n1,\n2,\n")
    with pytest.raises(ValueError, match="No valid"):
        repair(d, inspect(d, {"id": "text", "x": "number"}), Plan(medians=["x"]))


def test_multiple_names_cannot_be_mapped_to_one_field():
    d = csv("a,b\n1,2\n")
    with pytest.raises(ValueError, match="Duplicate"):
        repair(d, inspect(d, {"c": "integer"}), Plan(renames={"a": "c", "b": "c"}))


def test_fixes_do_not_hide_failures_after_gaps_in_the_index():
    d = csv("item,n\nA,1\nA,1\nB,no\nC,3\n")
    r = inspect(d, {"item": "text", "n": "integer"})
    p = repair(d, r, Plan(deduplicate=True))
    assert p.report.issues.Record.tolist() == [3]


def test_inferred_types_do_not_create_schema_changes_in_preview():
    d = csv("units\n1\n2\n3\n")
    p = repair(d, inspect(d), Plan(edits=[(3, "units", "bad")]))
    assert not p.report.reference and p.report.drift.empty
    assert p.report.counts["Type errors"] == 1
    assert p.report.score == 66.67


def test_name_hints_are_advisory():
    d = csv("channel\nOnline\nStore\n")
    r = inspect(d, {"sales_channel": "text"})
    assert "Possible rename from channel" in r.drift.iloc[0].Suggestion
    assert repair(d, r, Plan()).frame.columns.tolist() == ["channel"]


def test_date_header_does_not_hide_type_shift():
    d = csv("order_date\n300\n400\n")
    r = inspect(d, {"order_date": "date"})
    assert r.drift.iloc[0]["Observed"] == "integer"
    assert r.counts["Invalid dates"] == 2
