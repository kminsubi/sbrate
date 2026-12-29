# -*- coding: utf-8 -*-
"""2027년 연초(연도 경계 · 월 공시일 전환 · YYYY-MM-01 경계) 회귀 테스트.

2027-01-01 전후에 아래 경계가 깨지지 않는지 고정한다.
  [1] 정기예금 공시월(YYYYMM → YYYY-MM-01)과 공시 갱신 가드의 연도 경계
  [2] ISA/IRP 공시 기준월 · 적용월 계산의 12월 → 다음 해 1월 넘김
  [3] FISIS 경영관리 최신 완료 분기(2027-01-01 → 2026Q4, 2027-04-01 → 2027Q1)
  [4] 분기 비교 경계(전분기 · 전년동기 · 분기 말일)
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
CRAWLER = ROOT / "crawler"
for _path in (str(ROOT), str(CRAWLER)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fsb = _load("fsb_2027_boundary", CRAWLER / "fsb.py")
lifeplan = _load("lifeplan_2027_boundary", CRAWLER / "lifeplan_irp_disclosure.py")
pension_rates = _load("pension_rates_2027_boundary", CRAWLER / "pension_rates.py")

import fisis_management as fm  # noqa: E402
import management_executive_matrix as mx  # noqa: E402
import management_intelligence as mi  # noqa: E402


# ── [1] 정기예금 공시월 ────────────────────────────────────────────────────
def test_format_dcls_month_year_rollover():
    assert fsb.format_dcls_month("202612") == "2026-12-01 00:00:00.0"
    assert fsb.format_dcls_month("202701") == "2027-01-01 00:00:00.0"
    assert fsb.format_dcls_month("202712") == "2027-12-01 00:00:00.0"
    assert fsb.format_dcls_month("2027-01") is None
    assert fsb.format_dcls_month(None) is None


def test_formatted_2027_january_basis_is_valid_month_disclosure():
    import data_quality as guard

    basis = fsb.format_dcls_month("202701")
    assert guard.valid_disclosure_basis(basis) == date(2027, 1, 1)
    # 2026-12 공시 → 2027-01 공시는 앞으로 나아간 정상 갱신이다.
    assert guard.is_forward_disclosure_refresh(date(2026, 12, 1), date(2027, 1, 1)) is True


# ── [2] ISA/IRP 공시 기준월 · 적용월 ───────────────────────────────────────
def test_pension_next_month_crosses_year_boundary():
    assert pension_rates._next_month("2026-12") == "2027-01"
    assert pension_rates._next_month("2027-01") == "2027-02"
    assert pension_rates._next_month("2027-12") == "2028-01"
    assert pension_rates._next_month("2026-13") is None
    assert pension_rates._next_month("2026-00") is None
    assert pension_rates._next_month("bad") is None


def test_kb_monthly_rate_month_late_december_maps_to_january_2027():
    # 20일 이후 공시는 다음 달 적용월 — 2026-12-20 → 2027-01
    assert pension_rates._kb_monthly_rate_month({"disclosure_date": "2026-12-20"}) == "2027-01"
    assert pension_rates._kb_monthly_rate_month({"disclosure_date": "2026-12-31"}) == "2027-01"
    assert pension_rates._kb_monthly_rate_month({"disclosure_date": "2026-12-19"}) == "2026-12"
    assert pension_rates._kb_monthly_rate_month({"disclosure_date": "2027-01-20"}) == "2027-02"
    # 명시 rate_month 가 있으면 그 값을 그대로 쓴다.
    assert pension_rates._kb_monthly_rate_month(
        {"rate_month": "2027-01", "disclosure_date": "2026-07-31"}
    ) == "2027-01"


def test_irp_latest_month_metadata_new_year_without_explicit_month():
    item = {
        "category": "IRP",
        "disclosure_date": "2026-12-22",
        "disclosure_sources": [{"source_name": "KB퇴직연금_타사제공상품"}],
    }
    out = pension_rates.apply_irp_latest_month_metadata(dict(item))
    assert out["rate_month"] == "2027-01"


def test_lifeplan_parse_month_year_rollover():
    assert lifeplan.parse_month("2026.12") == ("2026-12-01", "2026-12")
    assert lifeplan.parse_month("2027.01") == ("2027-01-01", "2027-01")
    assert lifeplan.parse_month("2027-1") == ("2027-01-01", "2027-01")
    assert lifeplan.parse_month("2027.13") == (None, None)


# ── [3] FISIS 최신 완료 분기 ───────────────────────────────────────────────
@pytest.mark.parametrize(
    ("now", "expected", "end_month"),
    [
        (datetime(2026, 12, 31, 23, 30, tzinfo=fm.KST), "2026Q3", "202609"),
        (datetime(2027, 1, 1, 0, 30, tzinfo=fm.KST), "2026Q4", "202612"),
        (datetime(2027, 1, 2, 9, 0, tzinfo=fm.KST), "2026Q4", "202612"),
        (datetime(2027, 3, 31, 23, 59, tzinfo=fm.KST), "2026Q4", "202612"),
        (datetime(2027, 4, 1, 0, 5, tzinfo=fm.KST), "2027Q1", "202703"),
        (datetime(2027, 7, 1, 0, 5, tzinfo=fm.KST), "2027Q2", "202706"),
    ],
)
def test_latest_completed_quarter_across_year_boundary(now, expected, end_month):
    with patch.object(fm, "_now", return_value=now):
        assert fm._latest_completed_quarter() == expected
        assert fm._quarter_range() == ("202303", end_month)


def test_quarter_key_and_as_of_for_2027():
    assert fm._quarter_key("202612") == "2026Q4"
    assert fm._quarter_key("202703") == "2027Q1"
    assert fm._quarter_as_of("2027Q1") == "2027-03-31"
    assert fm._quarter_as_of("2026Q4") == "2026-12-31"


# ── [4] 분기 비교 경계 ─────────────────────────────────────────────────────
def test_quarter_navigation_crosses_year_boundary():
    assert mi._previous_quarter("2027Q1") == "2026Q4"
    assert mi._previous_quarter("2027Q2") == "2027Q1"
    assert mi._yoy_quarter("2027Q1") == "2026Q1"
    assert mi._quarter_bounds("2027Q1") == (date(2027, 1, 1), date(2027, 3, 31))
    assert mi._quarter_bounds("2026Q4") == (date(2026, 10, 1), date(2026, 12, 31))
    assert mi._quarter_rank("2027Q1") - mi._quarter_rank("2026Q4") == 1
    assert mx._previous_year_end("2027Q1") == "2026Q4"
    assert mx._previous_year_end("2027Q3") == "2026Q4"
