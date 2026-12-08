"""crawler/fsb.py 수집기 계약 테스트.

- 소스 응답이 JSON이 아니면(방화벽 차단 HTML) SourceError로 실패해야 한다.
- 모든 소스가 실패하면 종료코드 1로 끝나고 기존 JSON을 건드리지 않아야 한다.
- 은행명·금리·공시월 정규화가 기존 데이터 표기와 일치해야 한다.
"""

import importlib.util
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC = importlib.util.spec_from_file_location(
    "fsb_crawler", os.path.join(ROOT, "crawler", "fsb.py")
)
crawler = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(crawler)


def test_clean_bank_name_matches_existing_convention():
    assert crawler.clean_bank_name("OK저축은행") == "OK"
    assert crawler.clean_bank_name("디비저축은행") == "DB"
    assert crawler.clean_bank_name("엔에이치저축은행") == "NH"
    assert crawler.clean_bank_name("키움예스저축은행") == "키움YES"
    assert crawler.clean_bank_name("대명상호저축은행") == "대명"
    assert crawler.clean_bank_name("(주)애큐온저축은행") == "애큐온"


def test_parse_rate_normalizes_percent_strings():
    assert crawler.parse_rate("4.35%") == "4.35"
    assert crawler.parse_rate("4.00") == "4"
    assert crawler.parse_rate("") is None
    assert crawler.parse_rate(None) is None


def test_format_dcls_month():
    assert crawler.format_dcls_month("202611") == "2026-11-01 00:00:00.0"
    assert crawler.format_dcls_month("") is None


def test_non_json_response_raises_source_error(monkeypatch):
    class FakeResponse:
        status_code = 200
        headers = {"Content-Type": "text/html"}
        content = b"<br><center>The request / response that are contrary to the Web firewall security policies"

        def json(self):
            raise json.JSONDecodeError("Expecting value", "", 0)

    monkeypatch.setattr(crawler, "post_with_retry", lambda *a, **k: FakeResponse())

    with pytest.raises(crawler.SourceError) as error:
        crawler.fsb_records("4", "은행목록")

    assert "JSON이 아닌 응답" in str(error.value)
    assert "text/html" in str(error.value)


def test_all_sources_failing_exits_1_and_keeps_data(tmp_path, monkeypatch):
    update_file = tmp_path / "update_info.json"
    update_file.write_text(json.dumps({"last_update": "2026-11-23 06:10:07"}), encoding="utf-8")
    monkeypatch.setattr(crawler, "UPDATE_FILE", str(update_file))
    monkeypatch.setattr(crawler, "LATEST_FILE", str(tmp_path / "latest_rates.json"))

    def blocked():
        raise crawler.SourceError("차단됨(테스트)")

    monkeypatch.setattr(crawler, "collect_from_fsb", blocked)
    monkeypatch.setattr(crawler, "collect_from_finlife", blocked)

    with pytest.raises(SystemExit) as exit_info:
        crawler.main()

    assert exit_info.value.code == 1
    assert json.loads(update_file.read_text(encoding="utf-8"))["last_update"] == "2026-11-23 06:10:07"
