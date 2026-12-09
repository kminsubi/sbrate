"""통합연금포털(금융감독원) 원리금보장상품 현황 수집기.

퇴직연금(IRP/DC)에 편입 가능한 저축은행 정기예금은
금융감독원 통합연금포털 > 연금상품 비교공시 > 퇴직연금 비교공시 >
원리금보장상품 현황에서 금융사·만기·가입자구분별 약정금리로 통합 공시된다.

  https://www.fss.or.kr/fss/lifeplan/rtrmGoods/list.do?menuNo=200970

이 공시는 업권 전체(모든 퇴직연금사업자가 제공하는 타사 상품)를 한 화면에
보여주므로, 개별 저축은행 홈페이지가 해외 IP를 차단해도 수집할 수 있다.
(예: KB저축은행 connection reset, 하나저축은행 403, 저축은행중앙회 WAF 차단)

수집 조건
  paramRepenProductType       = 2   (저축은행 예적금)
  paramRepenMemberDivision    = 3   (IRP), 2 (DC)
  paramRepenMemberDivision    = 1   (DB, 사용하지 않음)

응답은 10건 단위 페이지이며, POST pageIndex로 나머지 페이지를 읽는다.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import re
import time

import requests
import urllib3
from bs4 import BeautifulSoup


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_URL = "https://www.fss.or.kr/fss/lifeplan/rtrmGoods/list.do"
MENU_NO = "200970"
SOURCE_NAME = "통합연금포털_원리금보장상품"
SOURCE_PAGE = BASE_URL + "?menuNo=" + MENU_NO

PRODUCT_TYPE_SAVINGS_BANK = "2"  # 저축은행 예적금
MEMBER_DIVISIONS = (("3", "IRP"), ("2", "DC"))
PERIOD_KEYS = {3: "3m", 6: "6m", 12: "12m", 24: "24m", 36: "36m"}

KST = timezone(timedelta(hours=9))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
)

# 통합공시 표의 상품제공기관 표기를 서비스에서 쓰는 짧은 이름으로 맞춘다.
BANK_NAME_OVERRIDES = {
    "디비": "DB",
    "엔에이치": "NH",
    "키움예스": "키움YES",
    "제이티친애": "JT친애",
    "에스비아이": "SBI",
    "오케이": "OK",
    "아이비케이": "IBK",
    "비엔케이": "BNK",
    "케이비": "KB",
    "시케이": "CK",
    "에스제이": "SJ",
    "오에스비": "OSB",
    "에이치케이": "HK",
    "엠에스": "MS",
    "제이피": "JP",
    "에스비": "SB",
}


class SourceError(Exception):
    """통합공시 응답이 사용할 수 없는 상태일 때."""


def now_kst_text():
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def clean_bank_name(provider):
    """'애큐온저축은행' -> '애큐온'. 저축은행 상품이 아니면 None."""
    name = clean(provider).replace("(주)", "").replace("㈜", "")
    if not name.endswith("저축은행"):
        return None
    core = name[: -len("저축은행")].strip()
    if not core:
        return None
    return BANK_NAME_OVERRIDES.get(core, core)


def parse_rate(value):
    text = clean(value).replace("%", "").replace(",", "")
    if not text or not re.match(r"^\d+(\.\d+)?$", text):
        return None
    rate = float(text)
    if not (0 < rate <= 20):
        return None
    return rate


def parse_month(value):
    """'2026.11' -> '2026-11-01' (공시 기준월의 1일)."""
    match = re.match(r"^(\d{4})[.\-/](\d{1,2})", clean(value))
    if not match:
        return None, None
    year, month = int(match.group(1)), int(match.group(2))
    if not (1 <= month <= 12):
        return None, None
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}"


def product_label(name):
    """'(IRP)애큐온저축은행/정기예금/1년' -> '정기예금'."""
    text = clean(name)
    text = re.sub(r"^\((?:IRP|DC|DB)\)", "", text).strip()
    parts = [part.strip() for part in text.split("/") if part.strip()]
    if len(parts) >= 2:
        label = parts[1]
    elif parts:
        label = parts[0]
    else:
        return None
    label = re.sub(r"^.*저축은행", "", label).strip()
    return label or None


def _new_session():
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept-Language": "ko-KR,ko;q=0.9",
            "Referer": SOURCE_PAGE,
        }
    )
    return session


def _form(page, division):
    return {
        "pageIndex": str(page),
        "menuNo": MENU_NO,
        "orderByParam": "",
        "orderByColumn": "",
        "paramClassCd": "",
        "paramRepenMemberDivision": division,
        "paramSupplierNm": "",
        "paramSellerNm": "",
        "paramRepenProductType": PRODUCT_TYPE_SAVINGS_BANK,
        "paramInterestRateTerm": "",
        "paramDefaultOption": "",
    }


def parse_page(html):
    """표 행과 총 페이지 수를 돌려준다."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")
    rows = []

    if table is None:
        return rows, 0

    for tr in table.find_all("tr"):
        cells = tr.find_all("td")
        if len(cells) < 7:
            continue
        number = clean(cells[0].get_text())
        if not number.isdigit():
            continue

        button = tr.find("button", onclick=True)
        disclosure_date = rate_month = None
        if button is not None:
            args = re.findall(r"'([^']*)'", button.get("onclick") or "")
            if len(args) >= 3:
                disclosure_date, rate_month = parse_month(args[2])

        rows.append(
            {
                "product_type": clean(cells[1].get_text()),
                "product_name": clean(cells[2].get_text(" ")),
                "provider": clean(cells[3].get_text()),
                "term": clean(cells[4].get_text()),
                "rate": parse_rate(cells[5].get_text()),
                "member_division": clean(cells[6].get_text()),
                "disclosure_date": disclosure_date,
                "rate_month": rate_month,
            }
        )

    pages = [int(value) for value in re.findall(r"fnSearch\((\d+)\)", html)]
    return rows, (max(pages) if pages else 1)


def _fetch_page(page, division, timeout, retries):
    last_error = None
    for attempt in range(1, retries + 1):
        session = _new_session()
        try:
            if attempt == 1:
                session.get(SOURCE_PAGE, timeout=timeout, verify=False)
            response = session.post(
                BASE_URL,
                data=_form(page, division),
                timeout=timeout,
                verify=False,
            )
            if response.status_code != 200:
                raise SourceError(
                    f"통합연금포털 {division} {page}p: HTTP {response.status_code}"
                )
            return response.text
        except Exception as error:  # noqa: BLE001 - 네트워크 오류는 재시도
            last_error = error
            if attempt < retries:
                time.sleep(2)
        finally:
            session.close()
    raise SourceError(f"통합연금포털 {division} {page}p 실패: {last_error}")


def collect_rows(log=print, timeout=60, retries=2, workers=4):
    """IRP·DC 저축은행 예적금 공시 행을 모두 수집한다."""
    all_rows = []
    page_counts = {}

    for division, label in MEMBER_DIVISIONS:
        html = _fetch_page(1, division, timeout, retries)
        first_rows, total_pages = parse_page(html)
        if not first_rows:
            raise SourceError(f"통합연금포털 {label}: 1페이지 수집 0건(형식 변경 의심)")

        division_rows = list(first_rows)
        log(f"   {label}: {total_pages}페이지")

        if total_pages > 1:
            errors = []

            def worker(page):
                text = _fetch_page(page, division, timeout, retries)
                got, _ = parse_page(text)
                return got

            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                futures = {
                    pool.submit(worker, page): page
                    for page in range(2, total_pages + 1)
                }
                for future in futures:
                    page = futures[future]
                    try:
                        division_rows.extend(future.result())
                    except Exception as error:  # noqa: BLE001
                        errors.append(f"{page}p: {error}")

            if errors:
                raise SourceError(
                    f"통합연금포털 {label}: {len(errors)}페이지 수집 실패 "
                    f"({errors[0]})"
                )

        for row in division_rows:
            row["member_division"] = row["member_division"] or label
        page_counts[label] = total_pages
        all_rows.extend(division_rows)
        log(f"   {label}: {len(division_rows)}건")

    if not all_rows:
        raise SourceError("통합연금포털: 수집 0건")

    return all_rows, page_counts


def build_bank_results(rows, fetched_at=None):
    """행 목록을 data/irp_disclosure_rates.json의 banks 형식으로 집계한다.

    - 가입자구분 IRP를 우선 사용하고, IRP 값이 없는 만기만 DC로 보충한다.
    - 같은 은행·만기에 여러 퇴직연금사업자 상품이 있으면 가장 높은 약정금리를 쓴다.
    최고금리를 쓰는 이유는 SBRate가 '가장 유리한 가입 조건'을 보여주는
    서비스이고, 기존 저축은행 공시 수집(fsb.py)·IRP 병합도 같은 규칙이기 때문이다.
    """
    fetched_at = fetched_at or now_kst_text()
    banks = {}

    for row in rows:
        bank = clean_bank_name(row.get("provider"))
        if not bank:
            continue

        try:
            term = int(re.sub(r"[^0-9]", "", row.get("term") or ""))
        except ValueError:
            continue

        period = PERIOD_KEYS.get(term)
        rate = row.get("rate")
        if not period or rate is None:
            continue

        entry = banks.setdefault(
            bank,
            {
                "bank": bank,
                "rates": {key: None for key in PERIOD_KEYS.values()},
                "status": "verified_disclosure",
                "sources": [],
                "product": None,
                "updated_at": fetched_at,
                "verification_timezone": "Asia/Seoul",
            },
        )

        division = clean(row.get("member_division")).upper()
        division_priority = 0 if division == "IRP" else 1
        current = entry["_best"].get(period) if "_best" in entry else None
        better = (
            current is None
            or division_priority < current["division_priority"]
            or (
                division_priority == current["division_priority"]
                and rate > current["rate"]
            )
        )

        entry.setdefault("_best", {})
        if better:
            entry["_best"][period] = {
                "rate": rate,
                "division_priority": division_priority,
                "division": division,
                "product": row.get("product_name"),
                "disclosure_date": row.get("disclosure_date"),
                "rate_month": row.get("rate_month"),
            }

        label = product_label(row.get("product_name"))
        if label and not entry.get("product"):
            entry["product"] = label

    for bank, entry in banks.items():
        best = entry.pop("_best", {})
        months = []
        for period, item in best.items():
            entry["rates"][period] = item["rate"]
            if item.get("disclosure_date"):
                months.append(item["disclosure_date"])
            entry["sources"].append(
                {
                    "source_name": SOURCE_NAME,
                    "source_url": SOURCE_PAGE,
                    "product": item.get("product"),
                    "period": period,
                    "irp_rate": item["rate"],
                    "member_division": item.get("division"),
                    "disclosure_month": item.get("rate_month"),
                }
            )

        entry["disclosure_date"] = max(months) if months else None
        entry["rate_month"] = (
            entry["disclosure_date"][:7] if entry["disclosure_date"] else None
        )

    return banks


def collect(log=print, **kwargs):
    rows, page_counts = collect_rows(log=log, **kwargs)
    fetched_at = now_kst_text()
    return {
        "source_name": SOURCE_NAME,
        "source_url": SOURCE_PAGE,
        "fetched_at": fetched_at,
        "pages": page_counts,
        "raw_rows": len(rows),
        "banks": build_bank_results(rows, fetched_at),
    }


if __name__ == "__main__":
    import json

    result = collect()
    print(
        "저축은행",
        len(result["banks"]),
        "곳 /",
        result["raw_rows"],
        "행 /",
        result["pages"],
    )
    for bank, item in sorted(result["banks"].items()):
        print(bank, item["rates"], item.get("rate_month"))
    print(json.dumps(result["banks"], ensure_ascii=False, indent=1)[:1200])
