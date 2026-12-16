"""Archive comparison separates observed counts from labelled, rule-based inferences."""

import io
import zipfile

from worksthere.archives import compare_archives, inspect_archive


def _zip(entries, stamp=(2026, 1, 1, 0, 0, 0)):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return inspect_archive(buffer.getvalue(), "x.whl")


def _compare(first, second):
    result = compare_archives(first, second)
    assert result["complete"] is True
    return result


def test_identical_archives_have_no_changes_and_no_inference():
    entries = [("a.py", b"1"), ("b.py", b"2")]
    result = _compare(_zip(entries), _zip(entries))
    assert result["total_changes"] == 0 and result["inferred"] == []


def test_timestamp_only_is_inferred_only_when_nothing_else_changed():
    entries = [("a.py", b"1"), ("b.py", b"2")]
    result = _compare(_zip(entries), _zip(entries, stamp=(2026, 1, 1, 0, 5, 0)))
    assert result["summary"]["timestamp_only"] == 2
    assert [item["rule"] for item in result["inferred"]] == ["timestamp-only"]


def test_a_content_change_blocks_the_timestamp_inference():
    first = _zip([("a.py", b"1"), ("b.py", b"2")])
    second = _zip([("a.py", b"CHANGED"), ("b.py", b"2")], stamp=(2026, 1, 1, 0, 5, 0))
    result = _compare(first, second)
    assert result["summary"]["content_changed"] == 1
    assert result["inferred"] == []


def test_entry_order_alone_is_reported_as_order():
    first = _zip([("a.py", b"1"), ("b.py", b"2")])
    second = _zip([("b.py", b"2"), ("a.py", b"1")])
    result = _compare(first, second)
    assert result["summary"]["order_changed"] is True
    assert [item["rule"] for item in result["inferred"]] == ["entry-order"]


def test_added_and_removed_entries_are_counted_not_explained():
    result = _compare(_zip([("a.py", b"1")]), _zip([("b.py", b"1")]))
    assert result["summary"]["added"] == 1 and result["summary"]["removed"] == 1
    assert result["inferred"] == []


def test_incomplete_inspection_makes_no_claims():
    broken = inspect_archive(b"not a zip", "x.whl")
    result = compare_archives(broken, _zip([("a.py", b"1")]))
    assert result["complete"] is False
    assert "inferred" not in result
