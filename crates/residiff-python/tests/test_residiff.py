"""Run after `maturin develop` with: python -m pytest crates/residiff-python"""

import pytest

import residiff


@pytest.fixture
def files(tmp_path):
    old, new = tmp_path / "old.csv", tmp_path / "new.csv"
    rows = range(1, 101)
    old.write_text("id,price\n" + "".join(f"{i},{i * 1.005:.3f}\n" for i in rows))
    new.write_text("id,price\n" + "".join(f"{i},{i * 2.01:.3f}\n" for i in rows if i != 7))
    return old, new


def test_report(files):
    report = residiff.compare(*files, key="id")
    assert not report.is_equal
    content = report.to_dict()
    assert content["rows"]["changed"] == 99
    assert content["rows"]["removed"] == 1
    reading = content["columns"][0]["explanations"][0]["readings"][0]
    assert reading["rule"] == "scaling" and reading["params"]["factor"] == 2
    assert "consistent with" in str(report)
    assert "99 rows changed" in repr(report)


def test_key_may_be_a_list(files):
    old, _ = files
    assert residiff.compare(str(old), str(old), ["id"]).is_equal


def test_errors_are_python_exceptions(files):
    with pytest.raises(residiff.ResidiffError, match="nope"):
        residiff.compare(*files, key="nope")


def test_semicolons(files, tmp_path):
    old, _ = files
    copy = tmp_path / "copy.csv"
    copy.write_text(old.read_text().replace(",", ";"))
    assert residiff.compare(old, copy, "id").is_equal
    assert residiff.compare(copy, copy, "id", delimiter=";").is_equal
    with pytest.raises(residiff.ResidiffError, match="id;price"):
        residiff.compare(copy, copy, "id", delimiter=",")
