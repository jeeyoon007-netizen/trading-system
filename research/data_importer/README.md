# Historical Data Importer

## 1. 결론

`data_importer`는 공급자별 CSV 또는 Parquet 파일을 Research가 직접 해석하지
않도록 canonical Parquet으로 변환한다. 유료 API나 API key는 사용하지 않는다.

출력 경로는 다음과 같다.

```text
<output_dir>/<symbol>/<timeframe>.parquet
<output_dir>/<symbol>/<timeframe>.manifest.json
<output_dir>/<symbol>/<timeframe>.failure.json
```

canonical 컬럼과 순서는 아래와 같이 고정된다.

```text
timestamp, open, high, low, close, volume
```

## 2. 근거

Research pipeline의 `step_1_load_data`는
`<data_dir>/<symbol>/<timeframe>.parquet` 형식을 읽는다. importer 출력도 이
계약을 그대로 사용하므로 공급자 파일 형식이 바뀌어도 Research 코드는 수정할
필요가 없다.

timestamp 정책은 명시적이다.

- offset이 있는 timestamp는 설정한 `timezone`으로 변환한다.
- offset이 없는 timestamp는 설정한 `timezone`의 현지 시각으로 해석한다.
- canonical Parquet에는 해당 시장의 wall-clock을 timezone-naive
  `Datetime(us)`로 저장한다.
- DST 중복 시각은 offset이 없으면 거부한다.
- 존재하지 않는 DST 현지 시각은 거부한다.
- 숫자 epoch timestamp는 `timestamp.unit`이 없으면 거부한다.

검증 항목은 timestamp 정렬과 중복, null, 유한 숫자, 양수 가격, OHLC 관계,
0 이상 거래량, 같은 날짜 안의 intraday 간격이다. 어느 하나라도 실패하면
Parquet과 manifest를 정상 결과로 교체하지 않는다.

CSV와 Parquet 입력은 `HistoricalSourceReader` 계약을 공유하는
`CsvSourceReader`, `ParquetSourceReader`로 읽습니다. importer orchestration은
파일별 읽기 세부 구현에 직접 의존하지 않습니다.

## 3. 구현 방법

예시 설정은 [import.example.json](./import.example.json)에 있다. 설정 파일의
상대 경로는 설정 파일이 있는 디렉터리를 기준으로 해석한다.

```powershell
cd research
python -m data_importer --config data_importer/import.example.json
```

패키지를 설치한 환경에서는 다음 명령도 사용할 수 있다.

```powershell
import-historical-data --config data_importer/import.example.json
```

주요 설정은 다음과 같다.

| 설정 | 설명 |
|---|---|
| `input_path` | 공급자 CSV 또는 Parquet 경로 |
| `output_dir` | canonical 데이터 루트 |
| `input_format` | `auto`, `csv`, `parquet` |
| `mapping` | canonical 컬럼별 공급자 컬럼명 |
| `symbol` | 종목 또는 자산 식별자 |
| `market` | 시장 식별자 |
| `timeframe` | `15m`, `1h`, `1d` 형식 |
| `timezone` | IANA timezone 이름 |
| `source` | 데이터 출처 |
| `adjustment` | 무수정, 수정주가 등 조정 정책 설명 |
| `timestamp.format` | 문자열 timestamp의 `strptime` 형식 |
| `timestamp.unit` | 숫자 epoch의 `s`, `ms`, `us`, `ns` |
| `timestamp.ordering` | 역순 입력을 정렬하는 `sort` 또는 거부하는 `reject` |

manifest에는 `source`, `market`, `symbol`, `timeframe`, `timezone`,
`adjustment`, `date_range`, `rows`, 출력 Parquet의 `sha256`,
`imported_at`을 기록한다. 입력 파일 hash, mapping, timestamp 정책,
설정 hash도 변환 이력으로 함께 기록한다.

실패 report에는 source, market, symbol, timeframe, 입력 경로와 가능한 입력
hash, 설정 hash, 실패 시각, stage, error code, message를 기록합니다.
credential, 환경 변수 전체, 원본 행은 기록하지 않습니다.

## 4. 주의사항

- `tests/fixtures/data_importer` 데이터는 테스트 전용 예시이며 실제 시장
  데이터가 아니다.
- 기존 `research/data/raw`의 Parquet은 importer가 덮어쓰지 못한다.
- Harvester 소유 `research/data/kis`도 importer가 덮어쓰지 못한다.
- canonical Parquet과 manifest는 두 임시 파일 검증 후 함께 교체합니다.
  두 번째 교체가 실패하면 이전 출력 쌍을 backup에서 복구합니다.
- 성공한 동일 설정 재실행은 이전 latest failure report를 삭제합니다.
- `sort`는 역순 입력을 정렬하지만 중복 timestamp는 항상 거부한다.
- 같은 현지 날짜의 intraday bar 간격은 `timeframe`과 정확히 같아야 한다.
  점심 휴장 등 세션 내 불연속이 있는 파일은 사전에 세션별로 분리하거나 별도
  정책 확장이 필요하다.
- `imported_at`은 실행마다 바뀌지만 canonical Parquet에는 포함되지 않는다.
  따라서 동일 입력과 동일 설정으로 재실행하면 데이터 hash가 같다.
