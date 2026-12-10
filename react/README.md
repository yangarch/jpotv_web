# JPOTV — Ubuntu 한 대에서 수집과 React 웹 운영

`collector`가 채널을 검사하고, React 웹이 같은 Docker 볼륨의 결과를 읽습니다.
C 서버·Safari·SSH·SCP는 사용하지 않습니다. 영상은 사용자 브라우저가 원본 CDN에서 직접 재생합니다.

## B에서 실행

이 디렉터리(`react`)에서 실행합니다. Docker Engine과 Compose 플러그인이 필요합니다.

```bash
cp .env.example .env
# 필요하면 .env의 PLAYLIST_ID, 채널 범위, 검사 간격을 수정
# 처음 실행하거나 변경한 코드를 적용할 때
docker compose up -d --build

docker compose logs --tail=100 collector
```

웹 주소는 `http://B의-IP:21080`입니다. 기존 외부 포트와 웹 컨테이너 이름은 유지합니다.
첫 검사가 끝나면 화면에 결과가 나타납니다. 웹 재배포 중에도 Docker 볼륨의 결과는 보존됩니다.
기존 C의 작업은 B에서 실제 채널 재생을 확인한 뒤 중단합니다.

즉시 다시 검사하려면 수집기만 재시작합니다.

```bash
docker compose restart collector
docker compose logs -f --tail=20 collector
```

종료는 `docker compose down`입니다. `down -v`는 검사 결과 볼륨까지 삭제하므로 초기화할 때만 사용합니다.

## 설정

| 변수 | 기본값 | 의미 |
|---|---|---|
| PLAYLIST_ID | 15081508901533355307 | 목록 파일명의 숫자 부분 |
| CHANNEL_START / CHANNEL_END | 1 / 99 | 포함해서 검사할 번호 |
| SCAN_INTERVAL_SECONDS | 300 | 검사 시작 간격. 이전 검사가 끝나야 다음 검사를 시작 |
| PROBE_WORKERS / DECODE_WORKERS | 4 / 2 | 동시 목록 요청 / FFmpeg 작업 수 |
| REQUEST_TIMEOUT_SECONDS | 8 | HTTP 읽기·연결 대기 제한 |
| DECODE_TIMEOUT_SECONDS | 20 | 채널별 FFmpeg 전체 실행 제한 |
| STALE_SECONDS | 900 | 재검사 실패 시 이전 이미지 표시 유예 시간 |
| STANDBY_DIFFERENCE | 6 | 안내 화면 샘플과의 평균 밝기 차이 허용값 |

기본 URL은 다음 규칙으로 생성합니다. 번호와 파일명은 한 수집기에서 관리합니다.

```text
https://{channel}-nlivecdn.spotvnow.co.kr/{channel}/decr/medialist_{playlist_id}_hls.m3u8
```

## 검사와 표시 기준

- 전체 URL을 GET으로 확인하고 실제 HLS 목록을 파싱합니다. Master 목록은 낮은 비트레이트의 영상 rendition까지 따라갑니다.
- 후보만 FFmpeg로 디코딩해 JPEG 썸네일과 저해상도 프레임 최대 3장을 얻습니다. 고정 밝기 합계나 PNG 파일 크기로 방송 여부를 판단하지 않습니다.
- `playable`은 실제 프레임을 얻었다는 뜻입니다. 원하는 방송이 진행 중이라는 보장은 아닙니다.
- `unverified`는 목록은 있지만 재생을 확인하지 못한 후보입니다. 이미지가 없어도 사용자가 선택할 수 있습니다.
- 보호된 스트림은 우회하지 않고 재생 확인 필요로 표시합니다. 실제 서비스의 인증·DRM 호환성은 방송이 열릴 때 확인해야 합니다.
- 검은 화면·정지 화면은 화면 확인 필요로 표시합니다. 자동으로 비활성 채널로 단정하지 않습니다.
- 안내 화면은 등록된 샘플과 일치할 때만 분류하며, 화면의 체크박스로 포함해 볼 수 있습니다.
- `live_status`는 이전 검사와 마지막 영상 조각을 비교한 참고값입니다. 목록 진행 여부와 콘텐츠 내용은 별개입니다.
- 404/410, 접근 오류, DNS 오류, 타임아웃을 별도로 기록합니다. 전체 목록은 웹의 ‘전체 채널 검사 결과’에서 확인합니다.
- 최근 정상 이미지가 있으면 실패 상태를 유지한 채 ‘이전 확인 결과’로 표시합니다. 15분이 지나면 목록에서 제외됩니다.

React는 `/data/manifest.json`을 30초마다 읽습니다. 검사 회차별 이미지 폴더를 먼저 완성하고 JSON을 원자적으로 교체해, 부분 결과가 노출되지 않게 합니다.
웹 갱신 실패 시 이전 목록을 유지하고 경고합니다. 시청 중인 채널은 자동 갱신으로 다른 채널로 바꾸지 않습니다.
같은 채널의 주소가 바뀌면 새 주소를 적용합니다.

## 안내 화면 샘플 등록

실제로 방송이 없는 안내 화면의 **영상 영역만** 이미지로 저장합니다. 브라우저 전체 화면은 사용하지 않습니다.
FFmpeg가 있는 장비에서 다음과 같이 변환한 뒤 `collector/templates/`에 둡니다.

```bash
ffmpeg -i standby.png -vf scale=32:18,format=gray -frames:v 1 collector/templates/standby.pgm
docker compose restart collector
```

여러 안내 화면은 서로 다른 `.pgm` 파일로 등록할 수 있습니다. 샘플과 임계값은 실제 방송·대기 화면을 비교하며 조정해야 합니다.
샘플이 없는 초기 상태에서도 재생 검사와 썸네일 생성은 동작합니다.

## 재현 가능한 검사

Python 3.10 이상과 FFmpeg로 정상 HLS(MPEG-TS·fMP4), Master 목록, 오류 응답,
디코딩 실패, 이전 결과 보존·만료, 작업 중복 방지를 검사합니다. 실제 CDN은 호출하지 않습니다.

```bash
python3 -m unittest discover -s collector/tests -v
npm ci
CI=true npm test -- --watchAll=false --runInBand
CI=true npm run build
```

Linux 수집기 이미지로도 동일 검사를 실행할 수 있습니다.

```bash
docker compose build collector
docker compose run --rm --no-deps --entrypoint python3 -v "$PWD/collector:/app:ro" collector -m unittest discover -s /app/tests -v
```

Docker 없이 일회성 실방송 검사를 하려면, 이 디렉터리에서 다음을 실행합니다.

```bash
python3 collector/collector.py --once --output /tmp/jpotv-check
# 영상 디코딩 없이 URL·목록만 검사
python3 collector/collector.py --probe-only --output /tmp/jpotv-probe
```

결과는 지정한 폴더의 `manifest.json`, 이미지는 `generations/` 아래에 저장됩니다.
로컬 `npm start`를 쓸 때에는 `/data/`를 제공하는 별도 서버 연결이 필요합니다. 운영 구성은 Compose의 웹 컨테이너를 사용합니다.

## yangarch.net 운영 배포

운영 소스 경로는 `/home/data/jpotv_web`이고 공개 주소는 `jpotv.yangarch.net`입니다.
main의 React 변경은 self-hosted runner가 운영 저장소를 fast-forward한 뒤 빌드·수집기 테스트를 먼저 수행하고 적용합니다.
운영 경로의 `.env`, 안내 화면 샘플, Docker 데이터 볼륨은 runner의 임시 checkout 정리에 영향을 받지 않습니다.
다른 운영 경로를 쓸 때에는 저장소 변수 `JPOTV_DEPLOY_DIR`을 설정합니다.
같은 포트를 사용하는 이전 Flask 구현은 자동 배포하지 않습니다.

HTTPS는 호스트 Nginx와 기존 Certbot이 담당합니다. 관리자 인증이 가능한 서버 터미널에서 최초 한 번 실행합니다.

```bash
sudo certbot --nginx -d jpotv.yangarch.net --redirect
sudo certbot renew --cert-name jpotv.yangarch.net --dry-run
```

발급 후 `https://jpotv.yangarch.net` 접속과 HTTP→HTTPS 리다이렉트, 기존 Certbot 갱신 타이머를 확인합니다.
인증서 개인 키는 저장소나 앱 컨테이너에 복사하지 않습니다.

## 링크 자료 보관함

관리 화면은 `/archive/`입니다. 게시글·댓글·사용자 제공 자료, 내용 버전, URL, 등장 문맥을 SQLite에 연결해 보관합니다.
같은 URL이 다른 날 다른 경기에 사용되어도 등장 기록이 각각 남습니다. 제목이나 본문에 URL이 없던 글도 먼저 수집합니다.

- 갤러리: `https://gall.dcinside.com/mgallery/board/lists/?id=link`
- 목록 확인 주기: 기본 60초. 각 주기의 본문 확인 예산은 8개이며 새 글을 우선합니다. 기존 글 재확인의 최소 간격은 5분이고, 대기 문서가 많거나 응답이 느리면 실제 간격은 길어집니다.
- 초기 실행 시 최근 두 페이지를 발견 목록에 등록합니다. 댓글은 공개 읽기 API로 최대 10페이지를 확인하며, 제한·실패는 관리 화면에 표시합니다.
- 접속 실패는 삭제로 단정하지 않습니다. 명시적인 접근 불가를 두 번 확인하면 상태만 바꾸고 기존 자료는 유지합니다.
- 원래 URL과 쿼리값, 원문 표현, 줄 위치, 주변 문장, 요일·시간·경기명, 서비스·패턴 정보를 함께 저장합니다.
- 지원되지 않는 서비스는 도메인·경로를 기준으로 기록합니다. 발견한 외부 URL을 수집기가 자동 실행하거나 따라가지는 않습니다.
- 디시 첨부 이미지·디시콘·내부 서비스 주소(`dcinside.com`, `dcinside.co.kr` 및 하위 도메인)는 URL 기록·집계·내보내기에서 제외합니다. 기존 기록도 시작 시 같은 규칙으로 정리하며 게시글 원문과 출처 주소는 유지합니다.
- SPOTVNOW 분석기는 채널·목록 ID를 별도 추출합니다. 규칙은 `archive/extract.py`에 추가할 수 있으며 원문 버전은 재분석 근거로 보존됩니다.
- 날짜가 없는 요일·시간에는 임의의 경기 날짜를 부여하지 않습니다. 관리 화면의 수집일 필터는 한국 시간 기준입니다.
- 기존 영상 검사 결과와 정확히 같은 URL이면 검사 시각·상태도 별도 관측 이력으로 보관합니다.

### 관리자 로그인

계정은 `admin`이고 최초 실행 때 무작위 비밀번호가 생성됩니다. 비밀번호는 공개 웹이나 저장소에 포함되지 않습니다.
서버의 `react` 디렉터리에서 본인 터미널에만 출력해 확인합니다.

```bash
docker compose exec -T archive-api python3 manage.py password
```

세션 쿠키는 HTTPS·HttpOnly·SameSite=Strict로 제공하고, 변경 요청에는 CSRF 토큰을 검사합니다.
자료 API와 CSV/JSON 다운로드도 로그인해야 접근할 수 있습니다. 기본 세션 수명은 8시간입니다.

### 조회와 보관

URL 기록에서 검색 범위(전체 내용 / URL / 경기·방송명), 서비스, 주소 유형, 수집일을 지정할 수 있습니다.
‘수정 이력 포함’이 기본으로 선택되므로 이후 글이 수정되어도 예전 URL을 검색할 수 있습니다.
원문·이력 보기에서는 수집 시점별 본문을 텍스트로 확인합니다. 수집 HTML을 브라우저에서 실행하지 않습니다.
원문을 구할 수 없으면 ‘자료 직접 등록’에 내용을 붙여 넣고 출처를 사용자 제공 자료로 남깁니다.

내보내기는 현재 필터에 맞는 전체 등장 기록을 CSV 또는 JSON으로 제공합니다.
CSV는 스프레드시트 수식 실행을 막기 위해 위험한 텍스트 앞에 작은따옴표를 붙일 수 있습니다. 정확한 값은 JSON에도 보존됩니다.
SQLite는 `archive-data` 볼륨에 있으며 웹의 정적 파일 경로에는 마운트하지 않습니다.

일관된 DB 백업은 다음 명령으로 생성합니다. 비밀번호 파일도 별도로 안전하게 보관합니다.

```bash
docker compose exec -T archive-api python3 manage.py backup --file /archive/backup.sqlite3
docker compose cp archive-api:/archive/backup.sqlite3 ./archive-backup.sqlite3
```

백업 파일은 원문과 URL을 포함하므로 공개 폴더에 두지 않습니다.

수집 로그와 서비스 상태:

```bash
docker compose logs --tail=100 archive-worker
docker compose ps
```

추가 수집 요청·일시 중지·재개는 관리 화면에서 할 수 있습니다.
로그인 비밀번호가 설정된 `archive-data` 볼륨은 재배포해도 유지합니다.

### 개발 검사

프로젝트 루트의 `tools/check.sh`는 호출한 위치와 관계없이 저장소 루트를 찾아 컨테이너·Python·React 검사를 실행합니다.
Python 검사만 실행하려면 패키지를 설치한 환경에서 다음을 사용합니다.

```bash
python3 -m pip install -r archive/requirements.txt
python3 -m unittest discover -s archive/tests -v
```

폴링 사이에 올라왔다 삭제된 글과 아직 수집하지 못한 과거 자료는 복구를 보장하지 않습니다.
이미지 자체의 URL은 보관하지만 이미지 안에만 적힌 주소의 OCR, 임의의 난독화 복원, 단축 URL의 자동 추적은 현재 수행하지 않습니다.
