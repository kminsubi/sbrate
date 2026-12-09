# ISA·퇴직연금 공시자료 조사 기록 (2026-12-09)

SBRate의 ISA / 퇴직연금(IRP) 수집 범위를 정하기 위해 공식 통합공시를 직접 조회한 결과다.
조회 환경은 GitHub Actions와 같은 해외 IP 대역(AWS)이다.

## 1. 퇴직연금(IRP/DC) 정기예금 — 통합공시 있음 (연동 완료)

금융감독원 통합연금포털 > 연금상품 비교공시 > 퇴직연금 비교공시 > **원리금보장상품 현황**

- 화면: <https://www.fss.or.kr/fss/lifeplan/rtrmGoods/list.do?menuNo=200970>
- 수집 조건: `paramRepenProductType=2`(저축은행 예적금), `paramRepenMemberDivision=3`(IRP)·`2`(DC)
- 응답: 10건 단위 22페이지 × 2구분 = 428행, **27개 저축은행** (2026-12-09 조회, 공시 기준월 2026.11)
- 항목: 상품명, 상품제공기관(저축은행), 만기(12/24/36개월), 약정금리, 가입자구분(IRP/DC), 공시 기준월

`crawler/lifeplan_irp_disclosure.py`로 수집하고 `crawler/irp_disclosure_safe.py`에서
KB퇴직연금 타사제공상품 공시와 함께 `data/irp_disclosure_rates.json`에 기록한다.
통합공시에만 있는 은행은 `crawler/pension_rates.py`가 IRP 행으로만 추가한다(ISA 행은 만들지 않음).

## 2. ISA 예금 — 통합공시 없음

| 후보 | 확인 결과 |
| --- | --- |
| 금감원 금융상품통합비교공시 `finlife.fss.or.kr` 절세금융상품 > ISA (menuNo=700061) | 상품 개념·세제 설명만 있고 금리 목록이 없다. 정기예금 634건·적금 364건(79개 저축은행) 중 상품명에 ISA가 들어간 상품 0건 |
| 은행연합회 소비자포털 `portal.kfb.or.kr` ISA 전용 예금 금리비교 | 은행만 대상. 저축은행은 은행연합회 회원이 아니어서 제외 |
| 금융투자협회 ISA다모아 `dis.kofia.or.kr` | 신탁형 ISA 수수료, 일임형 ISA MP 수익률 공시. 예금 금리 없음 |
| 저축은행중앙회 `www.fsb.or.kr` | 접속은 되지만 WAF가 차단: `The request / response ... blocked`, `Detect client IP 52.12.223.87` |
| 금융결제원 | 계좌 통합조회 서비스. 상품 금리 공시 없음 |

즉 ISA 정기예금은 업권 통합공시가 없어 개별 저축은행 공식 페이지 수집이 유일한 경로다.

## 3. 개별 저축은행 홈페이지 접근성 (해외 IP 실측)

| 은행 | 결과 | 사유 |
| --- | --- | --- |
| KB | 실패 | `www.kbsavings.com` http/https 모두 TCP 연결 리셋(RemoteDisconnected/ConnectionReset) |
| 하나 | 실패 | `www.hanasavings.com` 전 경로 HTTP 403. UA·Referer·모바일 UA·http 모두 동일 |
| DB | 실패 | 홈페이지가 JS challenge(`/esp/dbsbPass`)를 반환. 기존 ISA API 경로 `/itb/dps/inr/selectDpstInrstGuidance.do`는 404, `/w2/...dpstInrstGuidance.xml`도 404 |
| OK | 실패 | 상품 API `/serviceEndpoint/httpService/request.json` HTTP 400. 모바일 홈은 접속됨 |
| 신한 | 불안정 | 연결 타임아웃이 잦고 간헐적으로 200. ISA API 응답도 타임아웃 |
| 우리금융·웰컴·애큐온·다올·한국투자·NH·SBI | 수집 성공/실패 반복 | 페이지 자체는 열리지만 응답 지연·차단이 반복 |

추가 후보(키움·모아·고려·상상인·페퍼·OSB·대신·더케이·푸른·바로·유안타·한화·IBK·BNK 등)도
같은 이유로 대부분 접속이 막히거나(WAF·타임아웃) ISA 취급 여부를 확인할 수 없었다.
그래서 확인되지 않은 은행의 ISA 행은 만들지 않았다. 확인된 은행(웰컴·애큐온·OSB·페퍼) 중
OSB·페퍼는 예금 상품 안내에 ISA가 없었다.

## 4. 결론

- 퇴직연금 IRP/DC: 통합공시 연동으로 수집 대상이 13곳 → **27곳**으로 늘었다.
  기존에 개별 홈페이지 수집이 실패하던 KB·신한·하나·OK·DB도 IRP 금리는
  오늘 재확인한 공식 통합공시 값으로 표시된다.
- ISA: 통합공시가 없고, 신규 은행은 해외 IP 차단으로 공식 페이지 확인이 불가능해
  기존 13곳을 유지한다. 실패 은행은 `stale_retained_after_fetch_error` 등으로 사유를 남긴다.
