# Research Automation Orchestrator

## 1. 결론

오케스트레이터는 매일 23:00(Asia/Seoul)에 KIS 모의투자 수급과 KRX 확정치를
교차 검증하고 feature Parquet과 연구 산출물을 Cloudflare R2에 보관합니다.
품질 기준은 입력 커버리지 100%, 종목 코드 불일치율 0%, 수급 오차율 0.5%
이하입니다.

Research gate를 통과하고 기존 Champion보다 점수가 0.05 초과 개선된 전략만
Champion으로 승격합니다. approval 역할 JWT가 설정된 경우 Paper deployment를
생성·활성화하며 Production은 생성하지 않습니다.

## 2. 근거

- 실전 KIS 자격 증명과 주문·정정·취소 계열 payload를 차단합니다.
- KIS 요청은 0.4초 간격과 최대 5회 지수 백오프를 적용합니다.
- `investor_trade_by_stock_daily`로 개인·외국인·기관계와 금융투자·투신·
  사모·은행·보험·종금·연기금·기타법인·기타단체 순매수를 저장합니다.
- 품질 검증이 실패해도 연구는 계속하지만 Champion 승격은 차단합니다.
- R2 업로드 후 객체 metadata의 SHA-256을 다시 조회합니다.
- Kakao 알림 실패는 데이터와 연구 산출물을 되돌리지 않습니다.

## 3. 구현 방법

```powershell
python -m pip install -e .
stockpulse-orchestrator kakao-auth
stockpulse-orchestrator daily --date 2026-06-12
stockpulse-orchestrator daemon
```

Kakao Developers에는 redirect URI를 정확히 등록합니다.

```text
개발: http://localhost:8765/oauth/kakao/callback
운영: https://alerts.example.com/oauth/kakao/callback
```

로컬 `kakao-auth` 명령은 localhost redirect만 처리합니다. Supabase에는
`migrations/001`부터 `004`까지 적용하고 `research`, `approval` 역할 JWT를
분리해 발급합니다. approval JWT가 없으면 로컬 Champion 포인터까지만
갱신됩니다.

## 4. 주의사항

- Kakao REST API 키만으로 메시지를 보낼 수 없으며 최초 OAuth 동의가 필요합니다.
- `talk_message` 동의 항목과 카카오톡 메시지 API 사용 설정이 필요합니다.
- KRX 확정 수급은 `pykrx`가 `KRX_ID`, `KRX_PW`로 로그인한 뒤
  `get_market_trading_value_by_date`를 호출해 조회합니다.
- 실거래와 Production 배포는 수행하지 않습니다.
