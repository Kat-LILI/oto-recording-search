# 녹음 접수와 검색 API

로컬 주소는 `http://127.0.0.1:8876`입니다. 로컬 서버는 이 컴퓨터에서만 사용합니다. 웹 화면에서 파일을 선택하면 브라우저가 아래 순서로 요청합니다.

| 메서드와 경로 | 요청 | 주요 응답 |
| --- | --- | --- |
| `GET /health` | 없음 | 준비 여부 `ready`, 저장 방식 `storage` |
| `POST /recordings` | multipart 폼의 `file` 한 개 | 202와 `recording.id`. 처리한 파일을 재사용하면 200 |
| `GET /recordings` | 없음 | 보관함의 녹음 목록 |
| `GET /recordings/{id}` | 녹음 ID | 처리 상태, 완료 후 발언 시각과 `audio_url` |
| `POST /recordings/{id}/search` | JSON의 `question` 문자열 | `matches`의 발언, 시작과 종료 시각, `playback_start` |
| `POST /compare` | `recording_ids`에 서로 다른 ID 2~5개와 `question` | 녹음별 결과 `groups` |
| `DELETE /recordings/{id}` | 녹음 ID | 해당 녹음과 결과 삭제 |

`recording.id`는 같은 녹음을 계속 조회할 때 씁니다. `request_id`는 API 호출마다 달라지며 서버 로그에서 그 요청을 찾는 데 씁니다.

## 한 파일을 검색하는 예

`meeting.m4a`는 사용이 허락된 녹음으로 준비합니다. 로컬 서버가 준비되면 저장소 최상위에서 다음 코드를 실행할 수 있습니다.

```python
from pathlib import Path
from scripts.client import Client

client = Client("http://127.0.0.1:8876")
status, body = client.upload(Path("meeting.m4a"))
recording_id = body["recording"]["id"]
detail = client.wait(recording_id, timeout=600)
result = client.search(recording_id, "최종 영상은 언제까지 올려야 해?")
for hit in result["matches"]:
    print(hit["playback_start"], hit["text"])
```

질문은 1~300자로 제한합니다. 일반 검색은 발언을 최대 세 건 반환합니다. 일정 검색은 시각과 변경 단서가 있는 발언을 모읍니다. 검색 근거가 부족하면 200과 빈 목록을 반환합니다.

## 오류 처리

| 상태 | 원인 | 처리 |
| --- | --- | --- |
| 401 | 강의실 입장 전 또는 세션 만료 | 접속번호로 다시 입장 |
| 404 | 녹음이 없거나 만료됨 | 보관함 새로 고침 |
| 409 | 녹음 처리 중이거나 전송 순서가 어긋남 | 상태 확인 후 다시 시도 |
| 413 | 허용 용량 초과 | 100 MiB 이하로 준비 |
| 415 | 지원하지 않는 형식 또는 확장자 불일치 | 실제 형식 확인 |
| 422 | 빈 질문이나 손상된 음성 | 입력 수정. 손상된 WAV 시연은 `DECODE_FAILED` |

강의실에서는 로그인한 브라우저에서 오토를 사용합니다. 웹 앱은 4 MiB가 넘는 파일을 나누어 전송합니다. 큰 파일은 전송과 모델 처리에 시간이 더 걸립니다.
