# 🚗 Parking Spot Saver · 주차 위치 저장

주차한 **층과 기둥**을 1초 만에 기록하고, 사진·GPS·무료주차 타이머까지 한 화면에서 확인하는
모바일 우선 오프라인 웹앱(PWA)입니다. 모든 기록과 사진은 **이 기기 안에만**(localStorage + IndexedDB)
저장되며 서버로 보내지 않습니다.

- 라이브: https://mega808-del.github.io/parking-spot-saver/
- 개인정보처리방침: https://mega808-del.github.io/cozypick-privacy/
- 문의: mega70707@gmail.com

## 기능

| # | 기능 | 설명 |
|---|------|------|
| 1 | 원터치 층·기둥 기록 | 층 칩(지상·B1~B5·직접입력) + 큰 기둥 입력(C-14, A3) + 빠른 표시 4종. 저장하면 화면 맨 위에 **현재 내 차 위치** 히어로 카드 |
| 2 | 기둥·출구 사진 | 카메라(`capture="environment"`)·앨범 촬영, Canvas로 JPEG 압축 후 IndexedDB 저장(2장까지). 탭하면 크게 보기·삭제 |
| 3 | 야외 GPS + 지도 | `navigator.geolocation`으로 좌표·정확도 저장, 카카오맵·네이버지도·구글지도 바로가기 |
| 4 | 무료주차 타이머 | 프리셋(30분·1시간·2시간·3시간·직접입력)으로 실시간 카운트다운, 10분 이하 경고, 초과 표시, 알림(권한 허용 시) |
| 5 | 동승자 공유 · 최근 기록 | `navigator.share`(없으면 클립보드)로 층·기둥·시각·메모·지도 링크 문구 공유, 최근 20건 기록·`여기 다시 주차`·삭제(실행취소) |

## 구성

```
index.html               화면 구조
app.css                  디자인 (고대비 큰 글씨, 320~412px 대응)
app.js                   기능 전체 (저장·사진·GPS·타이머·공유·기록)
manifest.webmanifest     PWA 설치 정보
sw.js                    오프라인 캐시 (pss-v1)
icons/                   앱 아이콘 (P 배지 + 차량 실루엣)
tools/make_icons.py      아이콘 생성 스크립트 (PNG·SVG 동시 생성)
test/run_checks.py       Playwright 자동 검증 149건
```

## 검증

```bash
python3 test/run_checks.py     # 149/149 통과
```

- 5개 핵심 기능 전부, IndexedDB/localStorage 새로고침 유지, GPS 목킹과 지도 링크, 타이머 카운트다운·경고·초과,
  공유 문구와 클립보드 대체, 출차 완료·실행취소·다시 주차, 320/360/412px 가로 넘침·글자 잘림·터치 크기,
  서비스 워커 오프라인 재실행까지 확인합니다.

## 아이콘

`icons/icon.svg`·`icon-192.png`·`icon-512.png`는 짙은 네이비 배경에 **흰색 P 파킹 배지**와
**앰버색 자동차 실루엣**을 겹쳐, 한눈에 주차 앱으로 읽히도록 만들었습니다.

```bash
python3 tools/make_icons.py    # 아이콘 다시 생성
```
