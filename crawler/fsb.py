#!/usr/bin/env python3
"""저축은행 정기예금 금리 수집기.

수집 소스 (순서대로 시도)
1. 저축은행중앙회 공시 API (www.fsb.or.kr)
2. 금융감독원 금융상품통합비교공시 정기예금 (finlife.fss.or.kr)

2026-11-27부터 저축은행업권이 해외 IP 접속을 차단하면서, GitHub Actions(해외 러너)와
해외 서버에서는 fsb.or.kr이 HTTP 200 + 방화벽 차단 HTML을 돌려준다. 이 HTML을
response.json()이 파싱하다 "Expecting value: line 1 column 1 (char 0)"로 죽었고,
바깥 except가 이를 삼켜 exit 0으로 끝나 GitHub Actions가 성공으로 오인했다.

그래서 이 수집기는
- 소스 응답이 JSON이 아니면 상태코드·Content-Type·본문 앞부분을 남기고 실패로 기록하고,
- fsb가 막히면 금감원 공시(finlife)로 대체 수집하며,
- 두 소스 모두 실패하면 data/ 파일을 건드리지 않고 종료코드 1로 끝난다.

GitHub Actions는 이 종료코드 1을 실패로 감지한다(rate_update.yml의 deposit 스텝).
"""

import html as html_module
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests
import urllib3


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ==========================================
# 경로 설정
# ==========================================

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

LATEST_FILE = os.path.join(DATA_DIR, "latest_rates.json")
PREVIOUS_FILE = os.path.join(DATA_DIR, "previous_rates.json")
UPDATE_FILE = os.path.join(DATA_DIR, "update_info.json")
BANK_FILE = os.path.join(DATA_DIR, "banks.json")


# ==========================================
# 공통 설정
# ==========================================

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/150.0.0.0 Safari/537.36"
)

PERIODS = ("1", "3", "6", "12", "24", "36")

# 수집 결과가 이보다 적으면 비정상으로 보고 기존 JSON을 유지한다.
MIN_PRODUCTS = 250
MIN_BANKS = 60

KST = timezone(timedelta(hours=9))


class SourceError(Exception):
    """수집 소스가 사용할 수 없는 상태(차단·오류·형식 변경)일 때."""


def now_kst():
    return datetime.now(KST)


def log(message=""):
    print(message, flush=True)


# ==========================================
# 은행명 정리
# ==========================================

# 소스마다 표기가 달라(중앙회 영문 약칭 vs 금감원 한글 표기) 기존 데이터와
# 같은 이름으로 맞춘다. 기존 표기를 유지해야 순위·비교·이력이 끊기지 않는다.
BANK_NAME_OVERRIDES = {
    "디비": "DB",
    "엔에이치": "NH",
    "키움예스": "키움YES",
    "대명상호": "대명",
    "대아상호": "대아",
}


def clean_bank_name(name):
    name = str(name or "").strip()
    name = html_module.unescape(name)
    name = re.sub(r"<[^>]+>", "", name)
    name = name.replace("(주)", "").replace("㈜", "")
    name = name.replace("저축은행", "")
    name = name.strip()
    return BANK_NAME_OVERRIDES.get(name, name)


def parse_rate(value):
    """'4.35%' · '4.35' · '' 같은 값을 기존 데이터와 같은 문자열 금리로 바꾼다."""
    text = str(value or "").strip()
    if not text:
        return None
    text = text.replace("%", "").replace(",", "").strip()
    if not text or text in ("-", "N/A"):
        return None
    try:
        return f"{float(text):.2f}".rstrip("0").rstrip(".")
    except ValueError:
        return None


def empty_row(bank, product):
    row = {
        "bank": bank,
        "product": product,
        "top_1m": None,
        "top_3m": None,
        "top_6m": None,
        "top_12m": None,
        "top_24m": None,
        "top_36m": None,
        "base_1m": None,
        "base_3m": None,
        "base_6m": None,
        "base_12m": None,
        "base_24m": None,
        "base_36m": None,
        "reg_date": None,
        "join_target": None,
        "sweetener": None,
        "url": None,
        "homepage": None,
        "tel": None,
        "change_1": 0,
        "change_3": 0,
        "change_6": 0,
        "change_12": 0,
        "change_24": 0,
        "change_36": 0,
    }
    return row


def post_with_retry(url, *, headers, data, verify=True, timeout=30, tries=2):
    """네트워크 순간 오류만 재시도한다. (차단 응답은 재시도해도 같으므로 호출부에서 판단)"""
    last_error = None
    for attempt in range(1, tries + 1):
        try:
            return requests.post(
                url,
                headers=headers,
                data=data,
                verify=verify,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            last_error = exc
            if attempt < tries:
                log(f"   요청 실패({attempt}/{tries}) 후 재시도: {exc}")
                time.sleep(3)
    raise SourceError(f"요청 오류: {last_error}")


# ==========================================
# 1차 소스: 저축은행중앙회 (fsb.or.kr)
# ==========================================

FSB_URL = "https://www.fsb.or.kr/ratcodi_0100_02.jct"

FSB_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "*/*",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "Origin": "https://www.fsb.or.kr",
    "Referer": "https://www.fsb.or.kr/ratcodi_0100.act",
    "X-Requested-With": "XMLHttpRequest",
}

FSB_REGION_FILTER = {
    "END_NUM": "100000",
    "START_NUM": "1",
    "JOIN": "1|2|3|4|5|9",
    "SWECODE": "",
    "ORDERBY": "",
    "SEARCH_SELECT_IN": "",
    "SEARCH_TEXT_IN": "",
    "YN_SEOUL": "1",
    "YN_BUSAN": "1",
    "YN_DEAGU": "1",
    "YN_INCHEON": "1",
    "YN_KWANGJU": "1",
    "YN_DEAJEON": "1",
    "YN_ULSAN": "1",
    "YN_SEJONG": "1",
    "YN_KYUNGKI": "1",
    "YN_KANGWON": "1",
    "YN_CHUNGBUK": "1",
    "YN_CHUNGNAM": "1",
    "YN_JEONBUK": "1",
    "YN_JEONNAM": "1",
    "YN_KYUNGBUK": "1",
    "YN_KYUNGNAM": "1",
    "YN_JEJU": "1",
}


def fsb_records(dan, label):
    """중앙회 공시 API 호출. JSON이 아니면 차단/오류로 보고 사유를 남긴다."""
    payload = dict(FSB_REGION_FILTER)
    payload["DAN"] = dan
    json_text = json.dumps(payload, separators=(",", ":"))

    response = post_with_retry(
        FSB_URL,
        headers=FSB_HEADERS,
        data={"_JSON_": urllib.parse.quote(json_text)},
        verify=False,
        timeout=30,
    )

    content_type = (response.headers.get("Content-Type") or "").lower()
    body_head = response.content[:180]

    if response.status_code != 200:
        raise SourceError(
            f"fsb {label}: HTTP {response.status_code} "
            f"(content-type={content_type or '없음'}, 본문={body_head!r})"
        )

    if "json" not in content_type:
        raise SourceError(
            f"fsb {label}: JSON이 아닌 응답 "
            f"(content-type={content_type or '없음'}, 본문={body_head!r})"
        )

    try:
        result = response.json()
    except ValueError as exc:
        raise SourceError(f"fsb {label}: JSON 해석 실패({exc})")

    records = result.get("REC", [])
    if not isinstance(records, list):
        raise SourceError(f"fsb {label}: REC 형식 오류({type(records).__name__})")

    return records


def collect_from_fsb():
    log("소스 1) 저축은행중앙회(fsb.or.kr) 수집 시도")

    bank_records = fsb_records("4", "은행목록")
    rate_records = fsb_records("12", "정기예금금리")

    if not bank_records:
        raise SourceError("fsb 은행목록: 수집 0건")
    if not rate_records:
        raise SourceError("fsb 정기예금금리: 수집 0건")

    bank_list = sorted(
        {
            clean_bank_name(item.get("KOR_CO_NM", ""))
            for item in bank_records
            if isinstance(item, dict)
        }
        - {""}
    )

    rows = {}
    for item in rate_records:
        if not isinstance(item, dict):
            continue

        bank = clean_bank_name(item.get("KOR_CO_NM", ""))
        product = str(item.get("PRODUCT_NAME", "") or "").strip()
        if not bank or not product:
            continue

        row = empty_row(bank, product)
        for period in PERIODS:
            row[f"top_{period}m"] = parse_rate(item.get(f"TOP_{period}M_DAN"))
            row[f"base_{period}m"] = parse_rate(item.get(f"JUNG_{period}M_DAN"))
        row["reg_date"] = item.get("REG_DATE")
        row["join_target"] = item.get("JOIN_TARGET")
        row["sweetener"] = item.get("SWEETENER")
        row["url"] = item.get("PRODUCT_URL")
        row["homepage"] = item.get("URL")
        row["tel"] = item.get("TEL")

        rows[(bank, product)] = row

    log(f"   은행 {len(bank_list)}곳 · 상품 {len(rows)}건 수집")

    return bank_list, list(rows.values())


# ==========================================
# 2차 소스: 금감원 금융상품통합비교공시 (finlife.fss.or.kr)
# ==========================================

FINLIFE_LIST_URL = "https://finlife.fss.or.kr/finlife/svings/fdrmDpst/list.do"
FINLIFE_PAGE_URL = "https://finlife.fss.or.kr/finlife/svings/fdrmDpst/list.do?menuNo=700002"

# topFinGrpNo 030300 = 저축은행
FINLIFE_FORM_BASE = {
    "pageType": "ajax",
    "menuNo": "700002",
    "pageIndex": "1",
    "pageSize": "2000",
    "pageUnit": "2000",
    "total": "0",
    "areaType": "01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17",
    "topFinGrpNo": "030300",
    "areaCdNM": "전체",
    "topFinGrpNoNM": "전체",
    "joinDeny": "1",
    "joinDenyNM": "제한없음",
    "intrRateType": "S|M",
    "intrRateTypeNM": "전체",
    "joinWay": "1,2,3,4,5,9",
    "joinWayNM": "전체",
    "spclCndCd": "",
    "spclCndNm": "전체",
    "inputMoney": "10000000",
    "searchKeyword": "",
    "searchCondition": "",
    "listOrder": "intrRate2Desc",
    "logAdd": "",
    "menuId": "2000100",
    "searchFocus": "",
}


def format_dcls_month(value):
    """공시 기준월(202611)을 기존 데이터와 같은 날짜 문자열로 바꾼다."""
    text = str(value or "").strip()
    if len(text) >= 6 and text[:6].isdigit():
        return f"{text[0:4]}-{text[4:6]}-01 00:00:00.0"
    return None


def finlife_session():
    """목록 페이지를 한 번 열어 세션 쿠키를 받아 둔다. (만기별 조회에 재사용)"""
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Referer": FINLIFE_PAGE_URL,
            "X-Requested-With": "XMLHttpRequest",
        }
    )
    try:
        session.get(FINLIFE_PAGE_URL, timeout=30)
    except requests.RequestException as exc:
        raise SourceError(f"finlife: 목록 페이지 접속 실패({exc})")
    return session


def finlife_rows(session, term):
    """한 만기(saveTrm)의 정기예금 목록 HTML을 받아 상품 행을 돌려준다."""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise SourceError("finlife: beautifulsoup4 미설치")

    form = dict(FINLIFE_FORM_BASE)
    form["saveTrm"] = str(term)

    try:
        response = session.post(FINLIFE_LIST_URL, data=form, timeout=60)
    except requests.RequestException as exc:
        raise SourceError(f"finlife {term}개월: 요청 오류({exc})")

    if response.status_code != 200:
        raise SourceError(
            f"finlife {term}개월: HTTP {response.status_code} "
            f"(본문={response.content[:180]!r})"
        )

    soup = BeautifulSoup(response.text, "html.parser")
    parsed = []

    for tr in soup.select("tr.onOffTr"):
        cells = tr.find_all("td")
        if len(cells) < 8:
            continue

        bank = clean_bank_name(cells[1].get_text(strip=True))
        product = cells[2].get_text(" ", strip=True)
        if not bank or not product:
            continue

        parsed.append(
            {
                "bank": bank,
                "product": product,
                "base": parse_rate(cells[3].get_text(strip=True)),
                "top": parse_rate(cells[6].get_text(strip=True)),
                "join_target": cells[7].get_text(" ", strip=True) or None,
                "tel": (tr.get("data-caltel") or None),
                "homepage": (tr.get("data-hompurl") or None),
                "reg_date": format_dcls_month(tr.get("data-dclsmonth")),
            }
        )

    if not parsed:
        raise SourceError(
            f"finlife {term}개월: 상품 행 0건 "
            f"(페이지 형식 변경 가능성, 본문={response.content[:180]!r})"
        )

    return parsed


def collect_from_finlife():
    log("소스 2) 금감원 금융상품통합비교공시(finlife.fss.or.kr) 수집 시도")

    session = finlife_session()
    rows = {}
    bank_names = set()

    for index, term in enumerate(PERIODS):
        if index:
            time.sleep(0.5)
        parsed = finlife_rows(session, term)

        for item in parsed:
            key = (item["bank"], item["product"])
            bank_names.add(item["bank"])

            row = rows.get(key)
            if row is None:
                row = empty_row(item["bank"], item["product"])
                rows[key] = row

            # 같은 상품이 여러 건(단리·복리, 특약별)이면 가장 높은 금리를 남긴다.
            if item["top"] is not None:
                current = row[f"top_{term}m"]
                if current is None or float(item["top"]) > float(current):
                    row[f"top_{term}m"] = item["top"]
            if item["base"] is not None:
                current = row[f"base_{term}m"]
                if current is None or float(item["base"]) > float(current):
                    row[f"base_{term}m"] = item["base"]

            if not row.get("join_target") and item["join_target"]:
                row["join_target"] = item["join_target"]
            if not row.get("tel") and item["tel"]:
                row["tel"] = item["tel"]
            if not row.get("homepage") and item["homepage"]:
                row["homepage"] = item["homepage"]
                row["url"] = item["homepage"]
            if not row.get("reg_date") and item["reg_date"]:
                row["reg_date"] = item["reg_date"]

        log(f"   {term}개월 {len(parsed)}건")

    bank_list = sorted(bank_names)
    log(f"   은행 {len(bank_list)}곳 · 상품 {len(rows)}건 수집")

    return bank_list, list(rows.values())


# ==========================================
# 변화량 계산 · 저장
# ==========================================

def load_json_list(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def apply_changes(rows, previous_rows):
    previous = {}
    for old in previous_rows:
        if not isinstance(old, dict):
            continue
        previous[f"{old.get('bank', '')}|{old.get('product', '')}"] = old

    changed = 0
    for row in rows:
        old = previous.get(f"{row['bank']}|{row['product']}")
        if not old:
            continue
        for period in PERIODS:
            today = row.get(f"top_{period}m")
            yesterday = old.get(f"top_{period}m")
            if today is None or yesterday is None:
                continue
            try:
                row[f"change_{period}"] = round(float(today) - float(yesterday), 2)
            except (TypeError, ValueError):
                continue
            if row[f"change_{period}"]:
                changed += 1
    return changed


def write_json(path, payload):
    temp = f"{path}.tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=4)
    os.replace(temp, path)


def save_result(bank_list, rows, source):
    previous_rows = load_json_list(LATEST_FILE)
    if os.path.exists(LATEST_FILE):
        shutil.copy(LATEST_FILE, PREVIOUS_FILE)
    previous_rows = previous_rows or load_json_list(PREVIOUS_FILE)

    changed = apply_changes(rows, previous_rows)

    write_json(LATEST_FILE, rows)
    write_json(BANK_FILE, bank_list)
    write_json(
        UPDATE_FILE,
        {
            "last_update": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
            "count": len(rows),
            "bank_count": len(bank_list),
            "timezone": "Asia/Seoul",
            "source": source,
        },
    )

    log("")
    log("JSON 저장 완료")
    log(f"상품 수: {len(rows)}")
    log(f"은행 수: {len(bank_list)}")
    log(f"금리 변동: {changed}건")
    log(f"수집 소스: {source}")


def main():
    log("=" * 70)
    log("저축은행 금리 수집 시작")
    log("=" * 70)

    errors = []
    collected = None

    for source, collector in (("fsb", collect_from_fsb), ("finlife", collect_from_finlife)):
        try:
            bank_list, rows = collector()
        except SourceError as exc:
            errors.append(str(exc))
            log(f"   ⚠️ {source} 사용 불가: {exc}")
            continue
        except Exception as exc:  # 예상 밖 오류도 소스 실패로 처리하고 다음 소스로 넘어간다.
            errors.append(f"{source}: {type(exc).__name__}: {exc}")
            log(f"   ⚠️ {source} 예외: {type(exc).__name__}: {exc}")
            continue

        if len(rows) < MIN_PRODUCTS or len(bank_list) < MIN_BANKS:
            message = (
                f"{source}: 수집량 부족(상품 {len(rows)}건/{MIN_PRODUCTS}건, "
                f"은행 {len(bank_list)}곳/{MIN_BANKS}곳)"
            )
            errors.append(message)
            log(f"   ⚠️ {message}")
            continue

        collected = (source, bank_list, rows)
        break

    if collected is None:
        log("")
        log("❌ 금리 수집 실패 - 사용 가능한 소스가 없습니다.")
        for error in errors:
            log(f"   - {error}")
        log("기존 JSON 유지")

        # GitHub Actions 화면에 실패 사유가 바로 보이도록 어노테이션을 남긴다.
        summary = " | ".join(errors)[:900]
        log(f"::error title=정기예금 금리 수집 실패::기존 JSON을 유지했습니다. {summary}")
        sys.exit(1)

    source, bank_list, rows = collected
    save_result(bank_list, rows, source)
    log("크롤링 완료")


if __name__ == "__main__":
    main()
