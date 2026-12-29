"""정기예금 급변 가드 계약 테스트.

- 공시 기준일(reg_date)이 바뀐 행의 ±2.00%p 이상 변동(월 공시 갱신 등 공식 개정)은
  ERROR로 차단하지 않고 WARNING으로만 남긴다.
- 같은 공시 기준일 안에서의 ±2.00%p 이상 급변은 기존대로 ERROR로 차단한다.
- 정기예금이 오늘 발행되지 않았으면(update_info.last_update가 오늘이 아님)
  WARNING을 남긴다.
"""

import importlib.util
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location(
    "data_quality_guard", os.path.join(ROOT, "data_quality.py")
)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)

TODAY = guard.now_kst().strftime("%Y-%m-%d %H:%M:%S")
NOV = "2026-11-01 00:00:00.0"
DEC = "2026-12-01 00:00:00.0"


def _row(bank, product, reg_date, tops, changes=None):
    row = {"bank": bank, "product": product, "reg_date": reg_date}
    for period in guard.DEPOSIT_PERIODS:
        row[f"top_{period}m"] = tops.get(period)
        row[f"change_{period}"] = (changes or {}).get(period, 0)
    return row


def _base_rows(reg_date, tops, changes=None):
    rows = [
        _row(f"은행{i:03d}", "정기예금", reg_date, tops, changes)
        for i in range(160)
    ]
    rows.append(_row("우리금융", "회전정기예금", reg_date, {"12": "4.0", "24": "4.0"}))
    return rows


def _write(tmp_path, monkeypatch, latest, previous, last_update=TODAY):
    deposit = tmp_path / "latest_rates.json"
    previous_file = tmp_path / "previous_rates.json"
    update_info = tmp_path / "update_info.json"
    deposit.write_text(json.dumps(latest, ensure_ascii=False), encoding="utf-8")
    previous_file.write_text(json.dumps(previous, ensure_ascii=False), encoding="utf-8")
    update_info.write_text(
        json.dumps({"last_update": last_update, "count": len(latest)}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(guard, "DEPOSIT_FILE", str(deposit))
    monkeypatch.setattr(guard, "PREVIOUS_DEPOSIT_FILE", str(previous_file))
    monkeypatch.setattr(guard, "UPDATE_INFO_FILE", str(update_info))


def _issues(issues, key=None, level=None):
    return [
        item for item in issues
        if (key is None or item["key"] == key)
        and (level is None or item["level"] == level)
    ]


def _jinju(reg_date, top_1m, changes):
    return _row(
        "진주",
        "안심정기예금(부산,창원,울산) (창구전용)",
        reg_date,
        {"1": top_1m, "3": "3.68", "6": "3.77", "12": "3.92", "24": "3.94"},
        changes,
    )


def test_disclosure_refresh_jump_is_warning_not_blocking(tmp_path, monkeypatch):
    """2026-12-27 실제 사례: 11월 공시 1개월 1% → 12월 공시 3.00% (+2.00%p)."""
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(NOV, base) + [
        _jinju(NOV, "1", {}),
    ]
    latest = _base_rows(DEC, base) + [
        _jinju(DEC, "3", {"1": 2.0}),
    ]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    assert not _issues(issues, "deposit:large_rate_change", "ERROR")
    refresh = _issues(issues, "deposit:large_rate_change_disclosure_refresh", "WARNING")
    assert len(refresh) == 1
    assert "진주" in refresh[0]["message"]
    assert "+2.00%p" in refresh[0]["message"]
    assert "2026-11-01" in refresh[0]["message"] and "2026-12-01" in refresh[0]["message"]


def test_jump_without_disclosure_change_still_blocks(tmp_path, monkeypatch):
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(DEC, base) + [_jinju(DEC, "1", {})]
    latest = _base_rows(DEC, base) + [_jinju(DEC, "3", {"1": 2.0})]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    blocking = _issues(issues, "deposit:large_rate_change", "ERROR")
    assert len(blocking) == 1
    assert "진주" in blocking[0]["message"]
    assert not _issues(issues, "deposit:large_rate_change_disclosure_refresh")


def test_refresh_jump_does_not_hide_same_disclosure_jump(tmp_path, monkeypatch):
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(DEC, base) + [_jinju(NOV, "1", {})]
    latest = _base_rows(DEC, base) + [_jinju(DEC, "3", {"1": 2.0})]
    latest[0] = _row("은행000", "정기예금", DEC, dict(base, **{"12": "6.0"}), {"12": 2.5})
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    blocking = _issues(issues, "deposit:large_rate_change", "ERROR")
    assert len(blocking) == 1
    assert "은행000" in blocking[0]["message"]
    assert "+2.50%p" in blocking[0]["message"]


def test_sub_threshold_changes_stay_warning(tmp_path, monkeypatch):
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(NOV, base) + [_jinju(NOV, "3.5", {})]
    latest = _base_rows(DEC, base) + [_jinju(DEC, "4.2", {"1": 0.7})]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    assert not _issues(issues, level="ERROR")
    warning = _issues(issues, "deposit:large_rate_change", "WARNING")
    assert len(warning) == 1
    assert "+0.70%p" in warning[0]["message"]


def test_not_published_today_is_reported(tmp_path, monkeypatch):
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    rows = _base_rows(DEC, base) + [_jinju(DEC, "3", {})]
    _write(tmp_path, monkeypatch, rows, rows, last_update="2026-12-21 04:29:41")

    issues = []
    guard.validate_deposit(issues, "success")

    stale = _issues(issues, "deposit:not_published_today", "WARNING")
    assert len(stale) == 1
    assert "2026-12-21 04:29:41" in stale[0]["message"]


def test_published_today_has_no_freshness_warning(tmp_path, monkeypatch):
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    rows = _base_rows(DEC, base) + [_jinju(DEC, "3", {})]
    _write(tmp_path, monkeypatch, rows, rows, last_update=TODAY)

    issues = []
    guard.validate_deposit(issues, "success")

    assert not _issues(issues, "deposit:not_published_today")


# --- 공시 기준일(reg_date) 유효성 보강: 누락·이상값은 공시 갱신으로 인정하지 않는다 ---


def test_valid_disclosure_basis_requires_first_of_month_date():
    assert guard.valid_disclosure_basis("2026-12-01 00:00:00.0").isoformat() == "2026-12-01"
    assert guard.valid_disclosure_basis("2026-12-01").isoformat() == "2026-12-01"
    assert guard.valid_disclosure_basis(None) is None
    assert guard.valid_disclosure_basis("") is None
    assert guard.valid_disclosure_basis("not-a-date") is None
    assert guard.valid_disclosure_basis("2026-13-01") is None
    assert guard.valid_disclosure_basis("2026-12-02 00:00:00.0") is None


def test_missing_old_reg_date_is_not_a_disclosure_refresh(tmp_path, monkeypatch):
    """직전 행 reg_date가 None이어도 급변이 공시 갱신 WARNING으로 통과되면 안 된다."""
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(NOV, base) + [_jinju(None, "1", {})]
    latest = _base_rows(DEC, base) + [_jinju(DEC, "3", {"1": 2.0})]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    blocking = _issues(issues, "deposit:large_rate_change", "ERROR")
    assert len(blocking) == 1
    assert "진주" in blocking[0]["message"]
    assert not _issues(issues, "deposit:large_rate_change_disclosure_refresh")


def test_missing_new_reg_date_is_not_a_disclosure_refresh(tmp_path, monkeypatch):
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(NOV, base) + [_jinju(NOV, "1", {})]
    latest = _base_rows(DEC, base) + [_jinju(None, "3", {"1": 2.0})]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    blocking = _issues(issues, "deposit:large_rate_change", "ERROR")
    assert len(blocking) == 1
    assert "진주" in blocking[0]["message"]
    assert not _issues(issues, "deposit:large_rate_change_disclosure_refresh")


def test_invalid_new_reg_date_is_not_a_disclosure_refresh(tmp_path, monkeypatch):
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(NOV, base) + [_jinju(NOV, "1", {})]
    latest = _base_rows(DEC, base) + [
        _jinju("2026-12-02 00:00:00.0", "3", {"1": 2.0}),
    ]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    blocking = _issues(issues, "deposit:large_rate_change", "ERROR")
    assert len(blocking) == 1
    assert "진주" in blocking[0]["message"]
    assert not _issues(issues, "deposit:large_rate_change_disclosure_refresh")


def test_same_disclosure_date_different_string_is_not_a_refresh(tmp_path, monkeypatch):
    """같은 공시 기준일이면 문자열 표기만 달라도 공시 갱신이 아니다."""
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(DEC, base) + [_jinju("2026-12-01 00:00:00.0", "1", {})]
    latest = _base_rows(DEC, base) + [_jinju("2026-12-01", "3", {"1": 2.0})]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    blocking = _issues(issues, "deposit:large_rate_change", "ERROR")
    assert len(blocking) == 1
    assert "진주" in blocking[0]["message"]
    assert not _issues(issues, "deposit:large_rate_change_disclosure_refresh")


def test_month_disclosure_dates_refresh_across_string_formats(tmp_path, monkeypatch):
    """양쪽 모두 유효한 YYYY-MM-01이고 월이 다르면 표기가 달라도 공시 갱신이다."""
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(NOV, base) + [_jinju("2026-11-01", "1", {})]
    latest = _base_rows(DEC, base) + [_jinju("2026-12-01 00:00:00.0", "3", {"1": 2.0})]
    _write(tmp_path, monkeypatch, latest, previous)

    issues = []
    guard.validate_deposit(issues, "success")

    assert not _issues(issues, "deposit:large_rate_change", "ERROR")
    refresh = _issues(issues, "deposit:large_rate_change_disclosure_refresh", "WARNING")
    assert len(refresh) == 1
    assert "2026-11-01" in refresh[0]["message"] and "2026-12-01" in refresh[0]["message"]


# --- 2027 연도 경계 · 기준일 진행 방향 가드 ---

JAN = "2027-01-01 00:00:00.0"


def _fixed_now(monkeypatch, year, month, day, hour=0, minute=30):
    from datetime import datetime
    fixed = datetime(year, month, day, hour, minute, tzinfo=guard.KST)
    monkeypatch.setattr(guard, "now_kst", lambda: fixed)


def test_valid_disclosure_basis_accepts_2027_january_first():
    assert guard.valid_disclosure_basis(JAN).isoformat() == "2027-01-01"
    assert guard.valid_disclosure_basis("2027-01-01").isoformat() == "2027-01-01"


def test_is_forward_disclosure_refresh_only_when_basis_moves_forward():
    from datetime import date
    assert guard.is_forward_disclosure_refresh(date(2026, 12, 1), date(2027, 1, 1)) is True
    assert guard.is_forward_disclosure_refresh(date(2026, 11, 1), date(2026, 12, 1)) is True
    assert guard.is_forward_disclosure_refresh(date(2027, 1, 1), date(2026, 12, 1)) is False
    assert guard.is_forward_disclosure_refresh(date(2026, 12, 1), date(2026, 12, 1)) is False
    assert guard.is_forward_disclosure_refresh(None, date(2027, 1, 1)) is False
    assert guard.is_forward_disclosure_refresh(date(2026, 12, 1), None) is False


def test_year_rollover_dec_2026_to_jan_2027_is_a_disclosure_refresh(tmp_path, monkeypatch):
    """2027-01-01 연도 경계: 2026-12-01 → 2027-01-01 공시 갱신 급변은 WARNING으로 통과한다."""
    _fixed_now(monkeypatch, 2027, 1, 1)
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(DEC, base) + [_jinju(DEC, "1", {})]
    latest = _base_rows(JAN, base) + [_jinju(JAN, "3", {"1": 2.0})]
    _write(tmp_path, monkeypatch, latest, previous, last_update="2027-01-01 00:30:00")

    issues = []
    guard.validate_deposit(issues, "success")

    assert not _issues(issues, "deposit:large_rate_change", "ERROR")
    refresh = _issues(issues, "deposit:large_rate_change_disclosure_refresh", "WARNING")
    assert len(refresh) == 1
    assert "2026-12-01" in refresh[0]["message"] and "2027-01-01" in refresh[0]["message"]
    assert not _issues(issues, "deposit:not_published_today")


def test_backward_disclosure_basis_is_not_a_refresh_and_blocks(tmp_path, monkeypatch):
    """2027-01-01 → 2026-12-01 처럼 기준일이 되돌아간 급변은 공시 갱신이 아니라 차단한다."""
    _fixed_now(monkeypatch, 2027, 1, 1)
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    previous = _base_rows(JAN, base) + [_jinju(JAN, "1", {})]
    latest = _base_rows(DEC, base) + [_jinju(DEC, "3", {"1": 2.0})]
    _write(tmp_path, monkeypatch, latest, previous, last_update="2027-01-01 00:30:00")

    issues = []
    guard.validate_deposit(issues, "success")

    blocking = _issues(issues, "deposit:large_rate_change", "ERROR")
    assert len(blocking) == 1
    assert "진주" in blocking[0]["message"]
    assert not _issues(issues, "deposit:large_rate_change_disclosure_refresh")


def test_new_year_kst_freshness_compares_kst_date(tmp_path, monkeypatch):
    """2027-01-01 00:30 KST 기준: 전날 23:59:59 반영분은 미발행 경고, 당일 00:30 반영분은 경고 없음."""
    _fixed_now(monkeypatch, 2027, 1, 1)
    base = {"1": "3.5", "3": "3.5", "6": "3.5", "12": "3.5"}
    rows = _base_rows(JAN, base) + [_jinju(JAN, "3", {})]

    _write(tmp_path, monkeypatch, rows, rows, last_update="2026-12-31 23:59:59")
    issues = []
    guard.validate_deposit(issues, "success")
    stale = _issues(issues, "deposit:not_published_today", "WARNING")
    assert len(stale) == 1
    assert "2026-12-31 23:59:59" in stale[0]["message"]

    _write(tmp_path, monkeypatch, rows, rows, last_update="2027-01-01 00:30:00")
    issues = []
    guard.validate_deposit(issues, "success")
    assert not _issues(issues, "deposit:not_published_today")
