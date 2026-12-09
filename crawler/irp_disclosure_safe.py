import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import irp_disclosure as source
import lifeplan_irp_disclosure as lifeplan


BASE = Path(__file__).resolve().parent.parent
OUTPUT = BASE / "data" / "irp_disclosure_rates.json"
KST = timezone(timedelta(hours=9))


def _load_existing():
    try:
        with OUTPUT.open("r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return {}


def _browser_fetch(url):
    """Render the official KB disclosure page when requests receives an incomplete page."""
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.support.ui import WebDriverWait

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,3000")
    options.add_argument("--lang=ko-KR")

    driver = webdriver.Chrome(options=options)
    try:
        driver.get(url)
        WebDriverWait(driver, 25).until(
            lambda d: "저축은행/정기예금" in d.page_source
        )
        return driver.page_source, driver.current_url
    finally:
        driver.quit()


def _empty_rates():
    return {key: None for key in ("3m", "6m", "12m", "24m", "36m")}


def merge_lifeplan_banks(provider_banks, lifeplan_banks):
    """사업자 공시(KB) 결과에 통합연금포털 공시를 합친다.

    우선순위는 통합연금포털이다. 이유는 두 가지다.
    - 통합연금포털은 행마다 공시 기준월(예: 2026.11)이 명시돼 최신 여부를 확인할 수 있고,
      퇴직연금사업자 전체가 제공하는 저축은행 상품을 한 번에 담는다.
    - KB 타사제공상품 공시는 은행별 기준월이 없고, 2026년 8월 값이 남아
      data quality가 '공통공시 130일 미갱신'으로 경고하던 원인이었다.

    통합연금포털에 없는 만기·은행은 사업자 공시 값을 그대로 남긴다.
    """
    merged = {
        bank: {
            "bank": item.get("bank") or bank,
            "rates": dict(item.get("rates") or _empty_rates()),
            "status": item.get("status") or "not_found",
            "sources": list(item.get("sources") or []),
            "updated_at": item.get("updated_at"),
        }
        for bank, item in (provider_banks or {}).items()
        if isinstance(item, dict)
    }

    for bank, item in (lifeplan_banks or {}).items():
        if not isinstance(item, dict):
            continue

        target = merged.setdefault(
            bank,
            {
                "bank": bank,
                "rates": _empty_rates(),
                "status": "not_found",
                "sources": [],
                "updated_at": item.get("updated_at"),
            },
        )

        rates = target.setdefault("rates", _empty_rates())
        for key, value in (item.get("rates") or {}).items():
            if isinstance(value, (int, float)):
                rates[key] = value

        lifeplan_sources = [
            source_item
            for source_item in (item.get("sources") or [])
            if isinstance(source_item, dict)
        ]
        kept = [
            source_item
            for source_item in (target.get("sources") or [])
            if isinstance(source_item, dict)
            and source_item.get("source_name") != lifeplan.SOURCE_NAME
        ]
        target["sources"] = lifeplan_sources + kept

        if item.get("product"):
            target["product"] = item["product"]

        if item.get("disclosure_date"):
            target["disclosure_date"] = item["disclosure_date"]
        if item.get("rate_month"):
            target["rate_month"] = item["rate_month"]

        if item.get("updated_at"):
            target["updated_at"] = item["updated_at"]

    for item in merged.values():
        rates = item.get("rates") or {}
        found = sum(1 for value in rates.values() if isinstance(value, (int, float)))
        if found >= 3:
            item["status"] = "verified_disclosure"
        elif found >= 1:
            item["status"] = "verified_disclosure_partial"
        else:
            item["status"] = "not_found"

    return merged


def _merge_rows(primary, secondary, targets):
    """Keep the normal request result and fill only banks missing from it."""
    present = {row.get("bank") for row in primary if isinstance(row, dict)}
    merged = list(primary)
    for row in secondary:
        if not isinstance(row, dict):
            continue
        bank = row.get("bank")
        if bank not in targets or bank in present:
            continue
        merged.append(row)
        present.add(bank)
    return merged


def main():
    targets = source.load_targets()
    previous = _load_existing()
    all_rows = []
    source_errors = []
    render_errors = []
    source_results = []

    print("=" * 72)
    print("SBRate IRP disclosure safe refresh")
    print("=" * 72)

    for item in source.DISCLOSURE_URLS:
        try:
            html, final_url = source.fetch_html(item["url"])
            rows = source.parse_tables(
                html,
                item["name"],
                final_url,
                targets,
            )
            all_rows.extend(rows)
            print(item["name"], "requests rows=", len(rows))
            source_results.append(
                {
                    "name": item["name"],
                    "url": item["url"],
                    "status": "ok" if rows else "empty",
                    "raw_rows": len(rows),
                }
            )

            # KB's retirement-disclosure page can return a partially rendered
            # document to CI requests. Use a real browser only for the missing
            # banks; this preserves the fast requests path when it is complete.
            present_banks = {
                row.get("bank")
                for row in all_rows
                if isinstance(row, dict)
            }
            missing_banks = [bank for bank in targets if bank not in present_banks]

            if missing_banks:
                try:
                    browser_html, browser_url = _browser_fetch(item["url"])
                    browser_rows = source.parse_tables(
                        browser_html,
                        item["name"],
                        browser_url,
                        targets,
                    )
                    before = len(all_rows)
                    all_rows = _merge_rows(all_rows, browser_rows, targets)
                    print(
                        item["name"],
                        "browser rows=",
                        len(browser_rows),
                        "filled=",
                        len(all_rows) - before,
                    )
                except Exception as error:
                    render_errors.append({
                        "source": item["name"],
                        "error": str(error),
                    })
                    print(item["name"], "BROWSER ERROR:", error)

        except Exception as error:
            source_errors.append({
                "source": item["name"],
                "url": item["url"],
                "error": str(error),
            })
            print(item["name"], "ERROR:", error)

    # 2차 소스: 금융감독원 통합연금포털 원리금보장상품 현황(저축은행 예적금).
    # 개별 저축은행 홈페이지가 해외 IP를 막아도 수집할 수 있는 공식 통합공시다.
    lifeplan_banks = {}
    lifeplan_rows = 0

    try:
        lifeplan_result = lifeplan.collect(log=print)
        lifeplan_banks = lifeplan_result.get("banks") or {}
        lifeplan_rows = int(lifeplan_result.get("raw_rows") or 0)
        source_results.append(
            {
                "name": lifeplan.SOURCE_NAME,
                "url": lifeplan.SOURCE_PAGE,
                "status": "ok",
                "raw_rows": lifeplan_rows,
                "banks": len(lifeplan_banks),
            }
        )
        print(
            lifeplan.SOURCE_NAME,
            "rows=",
            lifeplan_rows,
            "banks=",
            len(lifeplan_banks),
        )
    except Exception as error:
        source_errors.append(
            {
                "source": lifeplan.SOURCE_NAME,
                "url": lifeplan.SOURCE_PAGE,
                "error": str(error),
            }
        )
        source_results.append(
            {
                "name": lifeplan.SOURCE_NAME,
                "url": lifeplan.SOURCE_PAGE,
                "status": "error",
                "error": str(error),
            }
        )
        print(lifeplan.SOURCE_NAME, "ERROR:", error)

    # Do not replace the last known disclosure with an empty result caused by
    # a temporary provider-site outage or parsing failure.
    if not all_rows and not lifeplan_banks:
        print("No verified disclosure rows collected; preserving previous file")
        if previous:
            raise SystemExit(2)
        raise SystemExit(3)

    targets = sorted(set(targets) | set(lifeplan_banks))

    banks = merge_lifeplan_banks(
        source.build_bank_results(all_rows, targets),
        lifeplan_banks,
    )

    verified_count = sum(
        1
        for item in banks.values()
        if str(item.get("status") or "").startswith("verified_disclosure")
    )

    if verified_count < 5:
        print(
            "Disclosure result too small; preserving previous file:",
            verified_count,
        )
        raise SystemExit(4)

    # GitHub Actions runners use UTC. Store verification timestamps explicitly
    # in KST so 00:30/06:30 runs are classified as the correct Korean date.
    now_text = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    for item in banks.values():
        if isinstance(item, dict):
            item["updated_at"] = now_text
            item["verification_timezone"] = "Asia/Seoul"

    payload = {
        "generated_at": now_text,
        "timezone": "Asia/Seoul",
        "strategy": "retirement_provider_disclosure",
        "sources": list(source.DISCLOSURE_URLS)
        + [{"name": lifeplan.SOURCE_NAME, "url": lifeplan.SOURCE_PAGE}],
        "source_errors": source_errors,
        "source_results": source_results,
        "render_errors": render_errors,
        "banks": banks,
        "raw_match_count": len(all_rows) + lifeplan_rows,
        "daily_refresh_verified": True,
    }

    source.save_json(OUTPUT, payload)
    print("verified banks:", verified_count)
    print("saved:", OUTPUT)


if __name__ == "__main__":
    main()
