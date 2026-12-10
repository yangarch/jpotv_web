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
