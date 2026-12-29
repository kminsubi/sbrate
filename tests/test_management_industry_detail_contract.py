from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PEER_JS = ROOT / "static" / "js" / "management_peer_compare.js"
PEER_CSS = ROOT / "static" / "css" / "management_peer_compare.css"
RUNTIME = ROOT / "management_report_v5_runtime.py"
TERMINOLOGY = ROOT / "static" / "js" / "management_terminology_patch.js"


class ManagementIndustryDetailContractTests(unittest.TestCase):
    def test_management_entry_opens_the_operational_management_indicator_view(self):
        """공용 진입 버튼은 4대금융 비교 탭이 아니라 경영지표(기본) 화면으로 연다.

        2026-09-16 `29fc180` 에서 공용 진입 시 peer 탭을 자동 활성화하던 동작을
        기본(경영지표) 화면으로 되돌렸다. peer 탭은 사용자가 직접 누를 때만 열린다.
        """
        text = PEER_JS.read_text(encoding="utf-8")
        self.assertIn("#management-report-open,#management-report-open-mobile", text)
        self.assertIn("if (!modal || modal.hidden) return;", text)
        self.assertIn("deactivatePeer('general');", text)
        self.assertNotIn("[160, 500, 1100].forEach", text)

    def test_peer_tab_is_activated_only_by_its_own_tab_click(self):
        text = PEER_JS.read_text(encoding="utf-8")
        self.assertIn("if (key === PEER_KEY) {", text)
        self.assertIn("event.preventDefault();\n          activatePeer();", text)

    def test_legacy_full_screen_matrix_is_not_injected_alongside_peer_tab(self):
        text = RUNTIME.read_text(encoding="utf-8")
        self.assertNotIn('src="/static/js/management_executive_matrix.js', text)
        self.assertNotIn('href="/static/css/management_executive_matrix.css', text)

    def test_shared_entry_is_named_management(self):
        text = TERMINOLOGY.read_text(encoding="utf-8")
        self.assertIn("'📑 경영관리'", text)

    def test_peer_view_hides_legacy_summary_and_only_keeps_horizontal_table_pan(self):
        text = PEER_CSS.read_text(encoding="utf-8")
        self.assertIn(".mp-peer-active #ids-overview-strip", text)
        self.assertIn(".mp-peer-active #mr-summary-heading", text)
        self.assertIn(".mp-table-wrap{width:100%;overflow-x:auto;overflow-y:hidden", text)
        self.assertIn(".mp-table-wrap::-webkit-scrollbar{height:0;width:0}", text)


if __name__ == "__main__":
    unittest.main()
