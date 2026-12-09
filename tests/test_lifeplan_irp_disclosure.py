"""통합연금포털 원리금보장상품(저축은행 예적금) 수집기 계약 테스트."""
import importlib.util
import sys
from pathlib import Path


CRAWLER = Path(__file__).resolve().parents[1] / "crawler"
if str(CRAWLER) not in sys.path:
    sys.path.insert(0, str(CRAWLER))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, CRAWLER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lifeplan = _load("lifeplan_irp_disclosure")
safe = _load("irp_disclosure_safe")


def _row(number, provider, term, rate, division, month="2026.11", product=None):
    product = product or f"({division}){provider}/정 기예금/{term}개월"
    return f"""
      <tr>
        <td>{number}</td>
        <td class="is-sticky">저축은행 예적금</td>
        <td><span>{product}</span></td>
        <td>{provider}</td>
        <td>{term}</td>
        <td>{rate}</td>
        <td>{division}</td>
        <td>
          <button class="b-search" type="button"
            onclick="modalDetail('2001034599312', '3', '{month}', '2', '{rate}', $(this))">
            <span>상세보기</span>
          </button>
        </td>
        <td>N</td>
      </tr>
    """


def _page(rows):
    return (
        "<html><body><table><tr><th>번호</th><th>상품구분</th><th>상품명</th>"
        "<th>상품제공기관</th><th>만기</th><th>약정금리</th><th>가입자구분</th>"
        "<th>퇴직연금사업자</th><th>디폴트옵션</th></tr>"
        + "".join(rows)
        + "</table>"
        + '<a href="javascript:fnSearch(3)">3</a>'
        + "</body></html>"
    )


def test_parse_page_reads_rows_and_pager():
    html = _page(
        [
            _row(1, "애큐온저축은행", 12, "4.13", "IRP"),
            _row(2, "DB저축은행", 24, "4.05", "DC", month="2026.10"),
            _row(3, "우리은행", 12, "3.10", "IRP"),
        ]
    )

    rows, pages = lifeplan.parse_page(html)

    assert pages == 3
    assert len(rows) == 3
    assert rows[0]["provider"] == "애큐온저축은행"
    assert rows[0]["term"] == "12"
    assert rows[0]["rate"] == 4.13
    assert rows[0]["member_division"] == "IRP"
    assert rows[0]["disclosure_date"] == "2026-11-01"
    assert rows[0]["rate_month"] == "2026-11"
    assert rows[1]["disclosure_date"] == "2026-10-01"

    # 비저축은행 상품은 집계 대상이 아니다.
    assert lifeplan.clean_bank_name("우리은행") is None


def test_build_bank_results_prefers_irp_and_highest_rate():
    rows = [
        {
            "product_name": "(IRP)DB저축은행/정 기예금/1년",
            "provider": "DB저축은행",
            "term": "12",
            "rate": 4.0,
            "member_division": "IRP",
            "disclosure_date": "2026-11-01",
            "rate_month": "2026-11",
        },
        {
            "product_name": "(IRP)DB저축은행/정 기예금/1년",
            "provider": "DB저축은행",
            "term": "12",
            "rate": 4.05,
            "member_division": "IRP",
            "disclosure_date": "2026-11-01",
            "rate_month": "2026-11",
        },
        {
            "product_name": "(DC)DB저축은행/정 기예금/1년",
            "provider": "DB저축은행",
            "term": "12",
            "rate": 9.9,
            "member_division": "DC",
            "disclosure_date": "2026-11-01",
            "rate_month": "2026-11",
        },
        {
            "product_name": "(DC)DB저축은행/정 기예금/6개월",
            "provider": "DB저축은행",
            "term": "6",
            "rate": 3.1,
            "member_division": "DC",
            "disclosure_date": "2026-11-01",
            "rate_month": "2026-11",
        },
        {
            "product_name": "(IRP)키움예스저축은행/정 기예금/1년",
            "provider": "키움예스저축은행",
            "term": "12",
            "rate": 4.08,
            "member_division": "IRP",
            "disclosure_date": "2026-11-01",
            "rate_month": "2026-11",
        },
    ]

    banks = lifeplan.build_bank_results(rows, "2026-12-09 09:00:00")

    assert banks["DB"]["rates"]["12m"] == 4.05  # IRP 우선, 동일 구분 내 최고금리
    assert banks["DB"]["rates"]["6m"] == 3.1  # IRP 없음 → DC로 보충
    assert banks["DB"]["rates"]["3m"] is None
    assert banks["DB"]["product"] == "정 기예금"
    assert banks["DB"]["disclosure_date"] == "2026-11-01"
    assert banks["DB"]["rate_month"] == "2026-11"
    assert banks["DB"]["status"] == "verified_disclosure"
    assert banks["키움YES"]["rates"]["12m"] == 4.08
    assert all(
        source["source_name"] == lifeplan.SOURCE_NAME
        for source in banks["DB"]["sources"]
    )


def test_merge_lifeplan_keeps_provider_values_for_missing_terms():
    provider = {
        "DB": {
            "bank": "DB",
            "rates": {"3m": None, "6m": None, "12m": 4.1, "24m": 4.1, "36m": 4.0},
            "status": "verified_disclosure",
            "sources": [
                {
                    "source_name": "KB퇴직연금_타사제공상품",
                    "source_url": "https://okbfex.kbstar.com/quics?page=C110015",
                    "product": "DB저축은행/정기예금",
                    "period": "12m",
                    "irp_rate": 4.1,
                }
            ],
            "updated_at": "2026-12-09 08:40:00",
        },
        "NH": {
            "bank": "NH",
            "rates": {"3m": None, "6m": None, "12m": 3.8, "24m": None, "36m": None},
            "status": "verified_disclosure_partial",
            "sources": [],
            "updated_at": "2026-12-09 08:40:00",
        },
    }
    lifeplan_banks = {
        "DB": {
            "bank": "DB",
            "rates": {"3m": None, "6m": 3.1, "12m": 4.05, "24m": None, "36m": None},
            "status": "verified_disclosure",
            "sources": [
                {
                    "source_name": lifeplan.SOURCE_NAME,
                    "source_url": lifeplan.SOURCE_PAGE,
                    "product": "(IRP)DB저축은행/정 기예금/1년",
                    "period": "12m",
                    "irp_rate": 4.05,
                }
            ],
            "product": "정기예금",
            "disclosure_date": "2026-11-01",
            "rate_month": "2026-11",
            "updated_at": "2026-12-09 09:00:00",
        },
        "모아": {
            "bank": "모아",
            "rates": {"3m": None, "6m": None, "12m": 4.1, "24m": 3.7, "36m": 3.5},
            "status": "verified_disclosure",
            "sources": [
                {
                    "source_name": lifeplan.SOURCE_NAME,
                    "source_url": lifeplan.SOURCE_PAGE,
                    "product": "(IRP)모아저축은행/정 기예금/1년",
                    "period": "12m",
                    "irp_rate": 4.1,
                }
            ],
            "product": "정기예금",
            "disclosure_date": "2026-11-01",
            "rate_month": "2026-11",
            "updated_at": "2026-12-09 09:00:00",
        },
    }

    merged = safe.merge_lifeplan_banks(provider, lifeplan_banks)

    # 통합공시(2026.11)가 사업자 공시 값보다 최신이므로 우선한다.
    assert merged["DB"]["rates"]["12m"] == 4.05
    # 통합공시에 없는 만기는 사업자 공시 값을 유지한다.
    assert merged["DB"]["rates"]["24m"] == 4.1
    assert merged["DB"]["rates"]["36m"] == 4.0
    assert merged["DB"]["rates"]["6m"] == 3.1
    # 두 소스가 모두 근거로 남는다.
    names = [source["source_name"] for source in merged["DB"]["sources"]]
    assert lifeplan.SOURCE_NAME in names
    assert "KB퇴직연금_타사제공상품" in names
    # 사업자 공시에만 있던 은행은 그대로 유지된다.
    assert merged["NH"]["rates"]["12m"] == 3.8
    assert merged["NH"]["status"] == "verified_disclosure_partial"
    # 통합공시에만 있던 은행은 새로 추가된다.
    assert merged["모아"]["rates"]["24m"] == 3.7
    assert merged["모아"]["status"] == "verified_disclosure"
