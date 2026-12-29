from pathlib import Path


INDEX = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_ai_market_panel_does_not_create_dashboard_scrollbars():
    # AI 시장 요약 패널(#ai-center-content)은 compact 클래스와 무관하게 항상
    # overflow:hidden 이어야 한다(긴 요약이 대시보드 세로 스크롤바를 만들지 않게).
    text = INDEX.read_text(encoding="utf-8")
    marker = "#ai-center-content{"
    start = text.index(marker)
    block = text[start:text.index("}", start) + 1]
    assert "overflow:hidden !important" in block


def test_ai_analysis_center_panel_keeps_overflow_hidden():
    import re
    text = INDEX.read_text(encoding="utf-8")
    blocks = re.findall(r"#ai-analysis-center\s*\{([^}]*)\}", text)
    assert blocks, "#ai-analysis-center 규칙이 없습니다"
    assert any("overflow:hidden !important" in block for block in blocks)
