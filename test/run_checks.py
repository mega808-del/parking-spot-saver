#!/usr/bin/env python3
"""Parking Spot Saver 자동 검증 (Playwright + Chromium).

검사 범위
  A. 기본 로드 · 구조 · PWA 메타
  B. 원터치 층·기둥 기록과 "현재 내 차 위치" 히어로 (기둥 없이도 저장)
  C. 기둥·출구 사진 저장 (Canvas 압축 → IndexedDB, 새로고침 유지, 확대·삭제)
  D. 야외 GPS + 카카오·네이버·구글 지도 링크
  E. 무료주차 타이머 (남은 시간 · 10분 경고 · 초과 · 직접입력)
  F. 동승자 공유 (navigator.share / 클립보드 대체)
  G. 출차 완료 · 최근 기록 · 여기 다시 주차 · 삭제/실행취소
  H. 320 / 360 / 412px 레이아웃 (가로 넘침·글자 잘림·터치 크기)
  I. 서비스 워커 오프라인 캐시
  J. 스크린샷 캡처 (downloads/)
  K. 첫 화면 동선: 360×740 스크롤 없이 촬영·앨범·GPS·층 + 사진만 / GPS만 저장
  L. 버튼 확대·위→아래 세로 배치 (v1.2.0): 촬영→앨범→GPS 풀폭 세로 배치, 층 4칸·타이머 3칸·표시 2칸 그리드
     각 버튼 높이·글씨 크기·글자 잘림 없음, 히어로·기록 버튼 크기
  M. 위치 이름(역지오코딩) · 지도에서 위치 고르기 (v1.3.0)
  N. 기록 동기화 · 눌러서 지도 안내 (v1.4.0): '주차 중'이 최근 기록 맨 위에 함께 표시되고
     저장·수정·출차 때마다 즉시 맞춰지며(중복 없음), GPS 기록을 누르면 카카오·네이버·구글
     지도 고르기 창이 열리고 닫기·배경·Escape·지도 선택으로 닫힌다.

실행: python3 test/run_checks.py
"""
import asyncio
import base64
import functools
import http.server
import io
import json
import os
import socketserver
import sys
import threading
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs

from PIL import Image
from playwright.async_api import async_playwright

# 이 환경의 Chromium은 공용 라이브러리를 별도 경로에서 읽는다 (없으면 무시)
for _lib in ("/workspace/.browserdeps/root/usr/lib/x86_64-linux-gnu",
             "/workspace/.libs/root/usr/lib/x86_64-linux-gnu"):
    if os.path.isdir(_lib):
        _cur = os.environ.get("LD_LIBRARY_PATH", "")
        if _lib not in _cur:
            os.environ["LD_LIBRARY_PATH"] = _lib + ((":" + _cur) if _cur else "")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "test", "_assets")
DOWNLOADS = "/workspace/downloads"
BROWSER_DIR = "/workspace/browser"
PORT = 8791
BASE = "http://127.0.0.1:%d" % PORT
GEO = {"latitude": 37.5665, "longitude": 126.9780, "accuracy": 12}

results = []


def record(ok, name, detail=""):
    results.append((bool(ok), name, detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (("  — " + str(detail)) if (detail and not ok) else ""))


async def check(page, name, js_expr=None, expect=None, timeout=None):
    """js_expr 결과가 expect와 같으면 PASS."""
    try:
        val = await page.evaluate(js_expr) if isinstance(js_expr, str) else js_expr
    except Exception as e:  # noqa: BLE001
        record(False, name, "evaluate 오류: %r" % (e,))
        return None
    ok = (val == expect) if expect is not None else bool(val)
    record(ok, name, "" if ok else "값=%r 기대=%r" % (val, expect))
    return val


def make_assets():
    os.makedirs(ASSETS, exist_ok=True)
    os.makedirs(BROWSER_DIR, exist_ok=True)
    os.makedirs(DOWNLOADS, exist_ok=True)
    make_pillar_photo(os.path.join(ASSETS, "photo1.jpg"))
    for name, color, size in (("photo2.jpg", (30, 90, 200), (1600, 2400)),
                              ("photo3.jpg", (20, 140, 90), (1200, 1200))):
        path = os.path.join(ASSETS, name)
        if not os.path.exists(path):
            img = Image.new("RGB", size, color)
            for x in range(0, size[0], 40):
                for y in range(0, size[1], 40):
                    if (x // 40 + y // 40) % 2 == 0:
                        for dx in range(min(40, size[0] - x)):
                            for dy in range(min(40, size[1] - y)):
                                img.putpixel((x + dx, y + dy), (245, 245, 245))
            img.save(path, "JPEG", quality=90)
    return [os.path.join(ASSETS, n) for n in ("photo1.jpg", "photo2.jpg", "photo3.jpg")]


def make_pillar_photo(path):
    """주차장 기둥 사진처럼 보이는 테스트 이미지 (스크린샷용)."""
    if os.path.exists(path):
        return
    import random
    from PIL import ImageDraw, ImageFilter, ImageFont
    random.seed(7)
    W, H = 2000, 1400
    img = Image.new("RGB", (W, H), (86, 88, 92))
    d = ImageDraw.Draw(img)
    # 콘크리트 벽 느낌 그라데이션
    for y in range(H):
        k = int(70 + 26 * (y / H))
        d.line([(0, y), (W, y)], fill=(k, k + 2, k + 6))
    # 바닥
    d.polygon([(0, 1080), (W, 1010), (W, H), (0, H)], fill=(112, 112, 116))
    # 노면 주차선
    d.polygon([(120, H), (300, H), (620, 1040), (420, 1040)], fill=(232, 196, 60))
    # 기둥
    px0, px1, py0, py1 = 900, 1500, 150, 1290
    d.rectangle([px0, py0, px1, py1], fill=(176, 174, 168))
    d.rectangle([px0, py0, px0 + 60, py1], fill=(206, 204, 198))
    d.rectangle([px1 - 60, py0, px1, py1], fill=(146, 144, 138))
    # 안전 스트라이프
    stripe_top = 1080
    for i in range(-2, 16):
        x = px0 + i * 44
        poly = [(x, stripe_top), (x + 22, stripe_top), (x + 62, py1), (x + 40, py1)]
        clipped = Image.new("RGB", (W, H), (0, 0, 0))
        ImageDraw.Draw(clipped).polygon(poly, fill=(228, 190, 40))
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).rectangle([px0, stripe_top, px1, py1], fill=255)
        img.paste(clipped, (0, 0), mask)
    # 안내 표지판
    d.rounded_rectangle([px0 + 90, py0 + 110, px1 - 90, py0 + 470], radius=18, fill=(24, 62, 160))
    d.rounded_rectangle([px0 + 90, py0 + 110, px1 - 90, py0 + 470], radius=18, outline=(255, 255, 255), width=10)
    font = None
    for fp in ("/workspace/fonts-tmp/NanumGothic-ExtraBold.ttf",
               "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if os.path.exists(fp):
            font = ImageFont.truetype(fp, 165)
            break
    d.text(((px0 + px1) / 2, py0 + 290), "C-14", font=font, fill=(255, 255, 255), anchor="mm")
    # 조명 얼룩 + 노이즈로 사진 느낌
    light = Image.new("L", (W, H), 0)
    ImageDraw.Draw(light).ellipse([-300, -500, 1200, 900], fill=90)
    light = light.filter(ImageFilter.GaussianBlur(220))
    img = Image.composite(Image.new("RGB", (W, H), (255, 252, 240)), img, light.point(lambda v: v // 2))
    noise = Image.effect_noise((W, H), 18).convert("L")
    img = Image.composite(Image.new("RGB", (W, H), (255, 255, 255)), img,
                          noise.point(lambda v: max(0, (v - 120) // 4)))
    img.filter(ImageFilter.GaussianBlur(0.6)).save(path, "JPEG", quality=88)


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=ROOT)
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd


LAUNCH_ARGS = ["--no-sandbox", "--disable-dev-shm-usage"]


async def new_page(ctx, script=None, fresh=True):
    """새 페이지. fresh=True면 이전 테스트의 localStorage 기록을 지우고 시작한다."""
    page = await ctx.new_page()
    if script:
        await page.add_init_script(script)
    await page.goto(BASE + "/", wait_until="load")
    if fresh:
        await page.evaluate("() => localStorage.clear()")
        await page.reload(wait_until="load")
    await page.wait_for_timeout(160)
    return page


async def set_state(page, state):
    await page.evaluate("s => localStorage.setItem('pss.v1', JSON.stringify(s))", state)
    await page.reload(wait_until="load")
    await page.wait_for_timeout(220)


# ────────── 외부 서비스 모의 응답 (역지오코딩 · 지도 타일) ──────────
# 검증이 실제 Nominatim·Overpass·타일 서버 상태에 흔들리지 않도록,
# 모든 컨텍스트가 아래 고정 응답을 받는다. 좌표는 요청에서 그대로 돌려준다.
NOMINATIM_BODY = {
    "place_id": 4242,
    "name": "덕림빌딩",
    "lat": "35.1466",
    "lon": "126.9012",
    "display_name": "덕림빌딩, 월산동, 남구, 광주, 전남광주통합특별시, 대한민국",
    "address": {
        "building": "덕림빌딩",
        "suburb": "월산동",
        "road": "덕림중앙길",
        "city_district": "남구",
        "city": "광주",
        "state": "전남광주통합특별시",
        "country": "대한민국",
        "country_code": "kr",
    },
}
# 건물·시설 이름이 없는 응답: '동네 · 도로명' 형식 검사용
NOMINATIM_ROAD_BODY = {
    "place_id": 4243,
    "name": "덕림중앙길",
    "lat": "35.1466",
    "lon": "126.9012",
    "display_name": "덕림중앙길, 월산동, 남구, 광주, 전남광주통합특별시, 대한민국",
    "address": {
        "road": "덕림중앙길",
        "quarter": "월산동",
        "suburb": "월산동",
        "borough": "남구",
        "city": "광주",
        "state": "전남광주통합특별시",
        "country": "대한민국",
        "country_code": "kr",
    },
}
TILE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
EXTERNAL_LOG = []


async def _mock_nominatim(route):
    EXTERNAL_LOG.append("nominatim")
    await route.fulfill(status=200, content_type="application/json; charset=utf-8",
                        body=json.dumps(NOMINATIM_BODY, ensure_ascii=False))


async def _mock_nominatim_road(route):
    EXTERNAL_LOG.append("nominatim-road")
    await route.fulfill(status=200, content_type="application/json; charset=utf-8",
                        body=json.dumps(NOMINATIM_ROAD_BODY, ensure_ascii=False))


async def _mock_tile(route):
    await route.fulfill(status=200, content_type="image/png", body=TILE_PNG)


async def _fail_nominatim(route):
    EXTERNAL_LOG.append("nominatim-fail")
    await route.abort()


NOMINATIM_HANDLERS = {"poi": _mock_nominatim, "road": _mock_nominatim_road, "fail": _fail_nominatim}


async def install_mocks(ctx, mode="poi"):
    """컨텍스트에 외부 서비스 모의 응답을 붙인다 (mode: poi · road · fail)."""
    await ctx.route("https://nominatim.openstreetmap.org/**", NOMINATIM_HANDLERS[mode])
    await ctx.route("https://tile.openstreetmap.org/**", _mock_tile)
    return ctx


async def make_ctx(browser, mocks="poi", **kwargs):
    ctx = await browser.new_context(**kwargs)
    await install_mocks(ctx, mocks)
    return ctx


# ────────────────────────────── A. 기본 구조 ──────────────────────────────
async def suite_A(ctx):
    page = await new_page(ctx)
    record(await page.title() == "주차 위치 저장 · Parking Spot Saver", "A1 타이틀", await page.title())
    record(await page.get_attribute("html", "lang") == "ko", "A2 html lang=ko")
    record(await page.get_attribute('link[rel="manifest"]', "href") == "./manifest.webmanifest", "A3 manifest 링크")
    record(await page.get_attribute('meta[name="theme-color"]', "content") == "#0E1B3A", "A4 theme-color")
    record(await page.is_visible("#hero"), "A5 히어로 표시")
    record("아직 저장한 위치가 없어요" in await page.inner_text("#hero"), "A6 빈 상태 안내 문구")
    record(await page.locator("#floorChips .chip").count() == 7, "A7 층 칩 7개")
    record(await page.locator("#tagChips .chip").count() == 4, "A8 빠른 표시 4개")
    record(await page.locator("#timerChips .chip").count() == 6, "A9 타이머 프리셋 6개")
    record(await page.locator(".capture-bar .cap-btn").count() == 3, "A10 촬영/앨범/GPS 3버튼")
    record(await page.inner_text("#btnCamera") == "📷\n사진 촬영하기", "A10b 촬영 버튼 라벨", await page.inner_text("#btnCamera"))
    record("앨범에서 사진 고르기" in await page.inner_text("#btnGallery"), "A10c 앨범 버튼 라벨")
    record("GPS 위치 잡기" in await page.inner_text("#btnGps"), "A10d GPS 버튼 라벨")
    # v1.2.2: '먼저 찍기'·'안 찍어도 됨' 중복 머리글을 없앴다 (버튼만 봐도 알 수 있음)
    record(await page.locator(".capture-head").count() == 0,
           "A10e 중복 머리글(.capture-head) 없음", await page.locator(".capture-head").count())
    body_text = await page.inner_text("body")
    record("먼저 찍기" not in body_text and "안 찍어도 됨" not in body_text,
           "A10e2 '먼저 찍기'·'안 찍어도 됨' 라벨 화면에 없음")
    gap = await page.evaluate("""() => {
        const p = document.querySelector('.capture-panel').getBoundingClientRect();
        const b = document.querySelector('#btnCamera').getBoundingClientRect();
        return Math.round(b.top - p.top); }""")
    record(0 <= gap <= 20, "A10e3 촬영 버튼이 패널 맨 위에 바로 표시(머리글 없음)", gap)
    record("선택 · 사진 2장" not in body_text, "A10f 헷갈리는 옛 배지 문구 없음")
    note = await page.inner_text("#gpsStatus")
    record("최대 2장" in note and "안 찍어도" in note and "기둥" in note,
           "A10g 사진 안내 문구(최대 2장·안 찍어도 저장)", note)
    record(await page.get_attribute("#cameraInput", "capture") == "environment", "A11 camera capture=environment")
    record("image/*" in (await page.get_attribute("#cameraInput", "accept") or ""), "A12 accept=image/*")
    record(await page.is_visible("#historyEmpty"), "A13 최근 기록 빈 안내")
    record(await page.is_hidden("#btnCancel"), "A13b 새 기록 화면에 취소 버튼 숨김")
    record(await page.is_hidden("#formClose"), "A13c 새 기록 화면에 닫기 버튼 숨김")
    foot = await page.inner_text(".foot")
    record("cozypick-privacy" in await page.get_attribute(".foot a", "href"), "A14 개인정보처리방침 링크")
    record("cozypick804@gmail.com" in foot, "A15 문의 메일 표기")
    # 아이콘 응답
    for path in ("icons/icon-192.png", "icons/icon-512.png", "icons/icon.svg", "icons/icon-maskable-512.png"):
        ok = await page.evaluate("""p => fetch(p).then(r => r.ok)""", path)
        record(ok is True, "A16 아이콘 응답 " + path)
    ico = await page.evaluate("""() => new Promise(res => { const i = new Image();
        i.onload = () => res(i.naturalWidth); i.onerror = () => res(0);
        i.src = './icons/icon.svg'; })""")
    record(ico == 512, "A17 icon.svg 렌더 512px", ico)
    await page.close()


# ────────────────────── B. 원터치 기록 · 현재 내 차 위치 ──────────────────────
async def suite_B(ctx):
    page = await new_page(ctx)
    await page.click('#floorChips .chip[data-floor="B2"]')
    record(await page.get_attribute('#floorChips .chip[data-floor="B2"]', "aria-pressed") == "true", "B1 층 칩 선택 표시")

    # 기둥 없이 층만 골라 저장 → 주차 직후 3초 동선 (기둥은 선택 사항)
    await page.click("#btnSave")
    await page.wait_for_timeout(320)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(bool(st) and st["active"] and st["active"]["floor"] == "B2", "B2 기둥 없이 층만으로 저장", st)
    record(bool(st) and st["active"]["pillar"] == "", "B3 기둥을 비워도 저장", st["active"] if st else None)
    record(await page.inner_text("#heroFloor") == "B2", "B4 히어로는 층만 크게 표시",
           await page.inner_text("#heroFloor") if await page.locator("#heroFloor").count() else None)
    record(await page.locator("#heroPillar").count() == 0, "B4b 빈 기둥은 히어로에 그리지 않음")

    # 지우고 기둥까지 넣는 본 흐름
    await page.evaluate("() => localStorage.removeItem('pss.v1')")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(220)
    await page.click('#floorChips .chip[data-floor="B2"]')
    await page.fill("#pillarInput", "c-14")
    await page.click('#tagChips .chip[data-tag="엘리베이터 앞"]')
    await page.click('#tagChips .chip[data-tag="출구 근처"]')
    await page.fill("#memoInput", "2번 출구 가까운 자리")
    await page.click("#btnSave")
    await page.wait_for_timeout(320)

    hero = await page.inner_text("#hero")
    record("현재 내 차 위치" in hero, "B5 히어로 '현재 내 차 위치'")
    record(await page.inner_text("#heroFloor") == "B2", "B6 히어로 층 B2", await page.inner_text("#heroFloor"))
    record(await page.inner_text("#heroPillar") == "C-14", "B7 기둥 대문자 정규화 C-14", await page.inner_text("#heroPillar"))
    record("방금 전" in await page.inner_text("#heroElapsed"), "B8 경과 시간 표시")
    record("엘리베이터 앞" in hero and "출구 근처" in hero, "B9 빠른 표시 히어로 반영")
    record("2번 출구 가까운 자리" in hero, "B10 메모 히어로 반영")
    record(await page.is_hidden("#formCard"), "B11 저장 후 폼 접힘 (1~2탭 흐름)")
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["active"]["pillar"] == "C-14" and st["active"]["floor"] == "B2", "B12 localStorage 기록")
    record(st["active"]["tags"] == ["엘리베이터 앞", "출구 근처"], "B13 태그 순서 저장", st["active"]["tags"])

    await page.reload(wait_until="load")
    await page.wait_for_timeout(220)
    record(await page.inner_text("#heroPillar") == "C-14", "B14 새로고침 후 유지")

    # 직접입력 층
    await page.click("#btnEdit")
    await page.wait_for_timeout(150)
    record(await page.is_visible("#formCard"), "B15 위치 수정 폼 열림")
    record(await page.is_visible("#btnCancel"), "B15b 수정 모드에서 취소 버튼 표시")
    record(await page.is_visible("#formClose"), "B15c 수정 모드에서 닫기 버튼 표시")
    await page.click('#floorChips .chip[data-floor="__custom"]')
    record(await page.is_visible("#floorCustom"), "B16 직접입력 칸 표시")
    await page.fill("#floorCustom", "지하 6층")
    await page.click("#btnSave")
    await page.wait_for_timeout(220)
    record(await page.inner_text("#heroFloor") == "지하 6층", "B17 직접입력 층 반영")
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["active"]["tags"] == ["엘리베이터 앞", "출구 근처"], "B18 수정해도 태그 유지")
    record(abs(st["active"]["parkedAt"] / 1000 - datetime.now().timestamp()) < 120, "B19 수정은 주차 시각 유지")

    # 아무것도 없이 저장 → 막힘 (층·사진·GPS 중 하나는 필요)
    await page.evaluate("() => localStorage.removeItem('pss.v1')")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(200)
    await page.click("#btnSave")
    record(await page.is_visible("#formError"), "B20 빈 폼으로 저장하면 오류 안내")
    record("사진·GPS" in await page.inner_text("#formError"), "B21 오류 문구에 사진·GPS 안내",
           await page.inner_text("#formError"))
    record(await page.evaluate("() => !localStorage.getItem('pss.v1')"), "B22 저장되지 않음")
    # 기둥만 있어도 저장된다
    await page.fill("#pillarInput", "A3")
    await page.click("#btnSave")
    await page.wait_for_timeout(300)
    record(await page.inner_text("#heroPillar") == "A3", "B23 기둥만 있어도 저장")
    await page.close()


# ───────────────────────── C. 사진 저장 ─────────────────────────
async def suite_C(ctx, photos):
    page = await new_page(ctx)
    await page.click('#floorChips .chip[data-floor="B1"]')
    await page.fill("#pillarInput", "A3")
    await page.set_input_files("#cameraInput", photos[0])
    await page.wait_for_timeout(350)
    record(await page.locator("#photoList .photo-thumb").count() == 1, "C1 사진 추가 썸네일")
    thumb_w = await page.evaluate("""() => { const i = document.querySelector('#photoList .photo-thumb img');
        return i && i.naturalWidth; }""")
    record(bool(thumb_w), "C2 썸네일 이미지 로드", thumb_w)

    await page.set_input_files("#cameraInput", photos[1])
    await page.wait_for_timeout(300)
    record(await page.locator("#photoList .photo-thumb").count() == 2, "C3 사진 2장")
    record(await page.get_attribute("#btnCamera", "disabled") is not None, "C4 2장이면 추가 버튼 비활성")

    await page.click("#btnSave")
    await page.wait_for_timeout(900)
    record(await page.locator("#heroPhotos .hero-photo").count() == 2, "C5 히어로 사진 2장")
    loaded = await page.evaluate("""() => { const a = [...document.querySelectorAll('#heroPhotos img')];
        return a.length === 2 && a.every(i => i.naturalWidth > 0); }""")
    record(loaded, "C6 히어로 사진 표시")
    info = await page.evaluate("""() => new Promise(res => { const req = indexedDB.open('pss-photos', 1);
        req.onsuccess = () => { const db = req.result;
            const tx = db.transaction('photos', 'readonly').objectStore('photos').getAll();
            tx.onsuccess = () => res(tx.result.map(r => ({ type: r.type, size: r.blob.size }))); };
        req.onerror = () => res('err'); })""")
    record(isinstance(info, list) and len(info) == 2, "C7 IndexedDB에 사진 2건", info)
    record(all(i["type"] == "image/jpeg" for i in info), "C8 JPEG로 압축 저장", info)
    record(all(i["size"] < 400_000 for i in info), "C9 사진 용량 압축(<400KB)", [i["size"] for i in info])

    await page.reload(wait_until="load")
    await page.wait_for_timeout(600)
    loaded2 = await page.evaluate("""() => { const a = [...document.querySelectorAll('#heroPhotos img')];
        return a.length === 2 && a.every(i => i.naturalWidth > 0); }""")
    record(loaded2, "C10 새로고침 후에도 사진 유지 (IndexedDB)")

    await page.click("#heroPhotos .hero-photo")
    await page.wait_for_timeout(400)
    record(await page.is_visible("#modal"), "C11 사진 탭 → 크게 보기")
    record(await page.evaluate("() => { const i = document.getElementById('modalImg'); return !!i.naturalWidth; }"), "C12 확대 이미지 표시")
    await page.click("#btnPhotoDelete")
    await page.wait_for_timeout(400)
    record(await page.is_hidden("#modal"), "C13 삭제 후 모달 닫힘")
    record(await page.locator("#heroPhotos .hero-photo").count() == 1, "C14 사진 1장 남음")
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(len(st["active"]["photos"]) == 1, "C15 기록에서도 사진 1장")
    await page.click("#heroPhotos .hero-photo")
    await page.wait_for_timeout(250)
    await page.click("#btnModalClose")
    await page.wait_for_timeout(150)
    record(await page.is_hidden("#modal"), "C16 모달 닫기 버튼")

    # 2장 초과 시도
    await page.click("#btnEdit")
    await page.wait_for_timeout(150)
    await page.set_input_files("#galleryInput", photos[1])
    await page.wait_for_timeout(250)
    rec = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1')).active.photos.length")
    record(rec == 1, "C17 기존 사진은 폼에서 유지(저장 전)", rec)
    await page.click("#btnSave")
    await page.wait_for_timeout(800)
    record(await page.locator("#heroPhotos .hero-photo").count() == 2, "C18 수정으로 2장 채움")
    await page.close()


# ───────────────────────── D. GPS · 지도 ─────────────────────────
async def suite_D(ctx):
    page = await new_page(ctx)
    await page.click("#btnGps")
    await page.wait_for_timeout(700)
    status = await page.inner_text("#gpsStatus")
    record("정확도" in status, "D1 GPS 정확도 표시", status)
    record("ok" in (await page.get_attribute("#gpsStatus", "class") or ""), "D2 GPS 성공 상태 클래스")
    await page.click('#floorChips .chip[data-floor="B3"]')
    await page.fill("#pillarInput", "D-7")
    await page.click("#btnSave")
    await page.wait_for_timeout(300)
    hrefs = await page.evaluate("""() => [...document.querySelectorAll('.map-btn')].map(a => a.getAttribute('href'))""")
    record(len(hrefs) == 3, "D3 지도 링크 3개", hrefs)
    record(any("map.kakao.com" in h for h in hrefs), "D4 카카오맵 링크")
    record(any("map.naver.com" in h for h in hrefs), "D5 네이버지도 링크")
    record(any("google.com/maps" in h for h in hrefs), "D6 구글지도 링크")
    record(all("37.5665" in h and "126.978" in h for h in hrefs), "D7 링크에 실제 좌표 포함", hrefs)
    gps = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1')).active.gps")
    record(abs(gps["lat"] - 37.5665) < 1e-4 and abs(gps["lng"] - 126.978) < 1e-4, "D8 GPS 좌표 저장", gps)
    targets = await page.evaluate("""() => [...document.querySelectorAll('.map-btn')].map(a => a.target)""")
    record(all(t == "_blank" for t in targets), "D10 지도 링크 새 창 열기")
    labels = await page.inner_text(".map-row")
    record("카카오맵" in labels and "네이버지도" in labels and "구글지도" in labels, "D11 지도 버튼 한글 라벨")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(250)
    record(await page.locator(".map-btn").count() == 3, "D12 새로고침 후 지도 링크 유지")
    await page.close()

    # GPS 없는 히어로: GPS 잡기 버튼
    page2 = await new_page(ctx)
    await page2.click('#floorChips .chip[data-floor="B1"]')
    await page2.fill("#pillarInput", "B2")
    await page2.click("#btnSave")
    await page2.wait_for_timeout(250)
    record(await page2.is_visible("#heroGps"), "D13 GPS 없으면 히어로에 GPS 잡기 버튼")
    await page2.click("#heroGps")
    await page2.wait_for_timeout(700)
    record(await page2.locator(".map-btn").count() == 3, "D14 히어로에서 GPS 저장 후 지도 링크")
    await page2.close()

    # 위치 거부 시 안내
    bad_ctx = await make_ctx(ctx.browser, viewport={"width": 360, "height": 800}, locale="ko-KR")
    page3 = await new_page(bad_ctx)
    await page3.evaluate("""() => {
        navigator.geolocation.getCurrentPosition = function (ok, err) {
            err({ code: 1, message: 'denied' });
        };
    }""")
    await page3.click("#btnGps")
    await page3.wait_for_timeout(300)
    record("위치 권한" in await page3.inner_text("#gpsStatus"), "D15 위치 거부 안내 문구")
    await bad_ctx.close()


# ───────────────────────── E. 무료주차 타이머 ─────────────────────────
async def suite_E(ctx):
    now = int(datetime.now().timestamp() * 1000)
    page = await new_page(ctx)
    await page.click('#floorChips .chip[data-floor="B2"]')
    await page.fill("#pillarInput", "C-14")
    await page.click('#timerChips .chip[data-min="30"]')
    await page.click("#btnSave")
    await page.wait_for_timeout(300)
    record(await page.is_visible("#timerBox"), "E1 타이머 표시")
    txt = await page.inner_text("#timerValue")
    record("남은" in txt, "E2 남은 시간 표시", txt)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["active"]["freeMinutes"] == 30, "E3 무료시간 저장", st["active"]["freeMinutes"])
    record("30분" in await page.inner_text("#timerBox"), "E4 무료주차 30분 라벨")
    # 초 단위가 보이는 구간(10분 이하)에서 카운트다운이 실제로 흐르는지
    await set_state(page, {"active": {"id": "t1", "floor": "B2", "pillar": "C-14", "tags": [], "memo": "",
                                      "parkedAt": now - 21 * 60 * 1000, "photos": [], "gps": None,
                                      "freeMinutes": 30, "notified": False}, "history": []})
    t1 = await page.inner_text("#timerValue")
    await page.wait_for_timeout(1300)
    t2 = await page.inner_text("#timerValue")
    record(t1 != t2, "E5 1초마다 카운트다운 갱신", (t1, t2))

    # 10분 이하 경고
    await set_state(page, {"active": {"id": "w1", "floor": "B2", "pillar": "C-14", "tags": [], "memo": "",
                                      "parkedAt": now - 22 * 60 * 1000, "photos": [], "gps": None,
                                      "freeMinutes": 30, "notified": False}, "history": []})
    cls = await page.get_attribute("#timerBox", "class")
    record("is-warn" in cls, "E6 10분 이하 경고 클래스", cls)
    record("곧 끝나요" in await page.inner_text("#timerBox"), "E7 10분 이하 경고 문구")
    record("초" in await page.inner_text("#timerValue"), "E8 10분 이하 초 단위 표시",
           await page.inner_text("#timerValue"))

    # 초과
    await set_state(page, {"active": {"id": "o1", "floor": "B2", "pillar": "C-14", "tags": [], "memo": "",
                                      "parkedAt": now - 45 * 60 * 1000, "photos": [], "gps": None,
                                      "freeMinutes": 30, "notified": False}, "history": []})
    cls = await page.get_attribute("#timerBox", "class")
    over = await page.inner_text("#timerValue")
    record("is-over" in cls, "E9 초과 클래스", cls)
    record("무료시간 초과 +" in over, "E10 초과 문구", over)
    record("추가 요금" in await page.inner_text("#timerNote"), "E11 초과 안내 문구")

    # 직접입력 90분
    await page.evaluate("() => localStorage.removeItem('pss.v1')")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(200)
    await page.click('#floorChips .chip[data-floor="B1"]')
    await page.fill("#pillarInput", "A1")
    await page.click('#timerChips .chip[data-min="__custom"]')
    record(await page.is_visible("#timerCustom"), "E12 직접입력 칸 표시")
    await page.fill("#timerCustom", "90")
    await page.click("#btnSave")
    await page.wait_for_timeout(300)
    record("1시간 30분" in await page.inner_text("#timerBox"), "E13 직접입력 라벨", await page.inner_text("#timerBox"))
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["active"]["freeMinutes"] == 90, "E14 직접입력 값 저장", st["active"]["freeMinutes"])

    # 설정 안 함
    await page.click("#btnEdit")
    await page.wait_for_timeout(150)
    await page.click('#timerChips .chip[data-min="0"]')
    await page.click("#btnSave")
    await page.wait_for_timeout(300)
    record(await page.locator("#timerBox").count() == 0, "E15 설정 안 함 → 타이머 없음")
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["active"]["freeMinutes"] is None, "E16 무료시간 null 저장")

    # 무료시간 직접입력 미기입 오류
    await page.evaluate("() => localStorage.removeItem('pss.v1')")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(200)
    await page.click('#floorChips .chip[data-floor="B1"]')
    await page.fill("#pillarInput", "Z9")
    await page.click('#timerChips .chip[data-min="__custom"]')
    await page.click("#btnSave")
    record("무료주차 시간" in await page.inner_text("#formError"), "E17 무료시간 미입력 오류")
    await page.close()


# ───────────────────────── F. 공유 ─────────────────────────
async def suite_F(ctx):
    share_script = """window.__shared = null;
        navigator.share = function (d) { window.__shared = d; return Promise.resolve(); };"""
    page = await new_page(ctx, share_script)
    await page.click('#floorChips .chip[data-floor="B4"]')
    await page.fill("#pillarInput", "E-22")
    await page.click('#tagChips .chip[data-tag="무빙워크 옆"]')
    await page.fill("#memoInput", "엘리베이터 옆")
    await page.click("#btnGps")
    await page.wait_for_timeout(600)
    await page.click("#btnSave")
    await page.wait_for_timeout(300)
    await page.click("#btnShare")
    await page.wait_for_timeout(300)
    shared = await page.evaluate("() => window.__shared")
    record(bool(shared), "F1 navigator.share 호출")
    text = (shared or {}).get("text", "")
    record("내 차 위치" in text, "F2 공유 문구 제목")
    record("B4" in text and "E-22" in text, "F3 공유 문구에 층·기둥", text)
    record("무빙워크 옆" in text and "엘리베이터 옆" in text, "F4 공유 문구에 표시·메모")
    record("지도:" in text and "map.kakao.com" in text, "F5 공유 문구에 지도 링크", text)
    record("무료주차" not in text, "F6 무료주차 없으면 문구 생략")
    record("공유했어요" in await page.inner_text("#toast"), "F7 공유 완료 토스트")
    await page.close()

    # navigator.share 없음 → 클립보드
    no_share = """window.__copied = null;
        try { Object.defineProperty(navigator, 'share', { value: undefined, configurable: true }); } catch (e) {}
        Object.defineProperty(navigator, 'clipboard', { configurable: true,
            value: { writeText: function (t) { window.__copied = t; return Promise.resolve(); } } });"""
    page2 = await new_page(ctx, no_share)
    await page2.click('#floorChips .chip[data-floor="지상"]')
    await page2.fill("#pillarInput", "T-1")
    await page2.click("#btnSave")
    await page2.wait_for_timeout(250)
    await page2.click("#btnShare")
    await page2.wait_for_timeout(350)
    copied = await page2.evaluate("() => window.__copied")
    record(bool(copied), "F8 공유 미지원 → 클립보드 복사")
    record("T-1" in (copied or ""), "F9 복사 문구에 기둥")
    record("복사했어요" in await page2.inner_text("#toast"), "F10 복사 토스트 안내")
    await page2.close()


# ─────────────── G. 출차 완료 · 최근 기록 · 다시 주차 ───────────────
async def suite_G(ctx):
    page = await new_page(ctx)
    await page.click('#floorChips .chip[data-floor="B2"]')
    await page.fill("#pillarInput", "C-14")
    await page.click('#tagChips .chip[data-tag="엘리베이터 앞"]')
    await page.click("#btnSave")
    await page.wait_for_timeout(250)
    await page.click("#btnExit")
    await page.wait_for_timeout(300)
    record("아직 저장한 위치가 없어요" in await page.inner_text("#hero"), "G1 출차 후 빈 상태")
    record(await page.locator(".history-item").count() == 1, "G2 최근 기록 1건")
    record(await page.inner_text("#historyCount") == "1", "G3 기록 개수 배지")
    item = await page.inner_text(".history-item")
    record("C-14" in item and "B2" in item and "엘리베이터 앞" in item, "G4 기록 내용", item)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["active"] is None and len(st["history"]) == 1, "G5 출차 상태 저장")
    record(await page.is_visible("#toastAction"), "G6 출차 직후 실행취소 버튼 노출")
    await page.wait_for_timeout(5400)
    record(await page.is_hidden("#toast"), "G7 안내가 5초 뒤 사라짐")
    record(await page.locator(".history-item").count() == 1, "G8 안내가 사라져도 기록은 유지")

    await page.reload(wait_until="load")
    await page.wait_for_timeout(250)
    record(await page.locator(".history-item").count() == 1, "G8b 새로고침 후 기록 유지")

    await page.close()

    # 실행취소
    page = await new_page(ctx)
    await page.click('#floorChips .chip[data-floor="B1"]')
    await page.fill("#pillarInput", "K-9")
    await page.click("#btnSave")
    await page.wait_for_timeout(250)
    await page.click("#btnExit")
    await page.wait_for_timeout(250)
    await page.click("#toastAction")
    await page.wait_for_timeout(300)
    record(await page.is_visible("#heroFloor"), "G9 출차 실행취소 → 히어로 복귀")
    record(await page.inner_text("#heroPillar") == "K-9", "G10 실행취소 기둥 유지")
    record(await page.locator(".history-item:not(.is-active)").count() == 0,
           "G11 실행취소 후 지난 기록 제거(주차 중만 남음)",
           await page.locator(".history-item").count())

    # 여기 다시 주차
    await page.click("#btnExit")
    await page.wait_for_timeout(250)
    await page.click('.history-item [data-act="reuse"]')
    await page.wait_for_timeout(300)
    record(await page.inner_text("#heroPillar") == "K-9", "G12 여기 다시 주차 → 히어로 복원")
    record("방금 전" in await page.inner_text("#heroElapsed"), "G13 다시 주차 시 주차 시각 갱신")
    record(await page.locator(".history-item:not(.is-active)").count() == 0,
           "G14 다시 주차한 기록은 지난 기록에서 제거")

    # 삭제 + 실행취소
    await page.click("#btnExit")
    await page.wait_for_timeout(250)
    await page.click('.history-item [data-act="del"]')
    await page.wait_for_timeout(250)
    record(await page.locator(".history-item").count() == 0, "G15 기록 삭제")
    record(await page.is_visible("#toastAction"), "G16 삭제 실행취소 버튼")
    await page.click("#toastAction")
    await page.wait_for_timeout(300)
    record(await page.locator(".history-item").count() == 1, "G17 삭제 실행취소 복원")

    # 20건 제한
    hist = []
    for i in range(25):
        hist.append({"id": "h%d" % i, "floor": "B1", "pillar": "P-%d" % i, "tags": [], "memo": "",
                     "parkedAt": 1770000000000 - i * 1000, "leftAt": 1770000000000 - i * 1000 + 600000,
                     "photos": [], "gps": None, "freeMinutes": None})
    await set_state(page, {"active": None, "history": hist[:20]})
    await page.click('#floorChips .chip[data-floor="B5"]')
    await page.fill("#pillarInput", "NEW-1")
    await page.click("#btnSave")
    await page.wait_for_timeout(300)
    await page.click("#btnExit")
    await page.wait_for_timeout(300)
    cnt = await page.locator(".history-item").count()
    record(cnt == 20, "G18 최근 기록 20건 제한", cnt)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["history"][0]["pillar"] == "NEW-1", "G19 최신 기록이 맨 위")
    await page.close()


# ───────────────────────── H. 레이아웃 ─────────────────────────
LAYOUT_JS = """() => {
  const de = document.documentElement;
  const vw = window.innerWidth;
  const overflow = de.scrollWidth - de.clientWidth;
  const wide = [...document.querySelectorAll('body *')].filter(el => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    if (getComputedStyle(el).position === 'fixed') return false;
    return r.right > vw + 1.5 || r.left < -1.5;
  }).map(el => el.className || el.tagName).slice(0, 6);
  const clipped = [...document.querySelectorAll('body *')].filter(el => {
    const cs = getComputedStyle(el);
    if (cs.overflowX !== 'hidden' || cs.textOverflow === 'ellipsis') return false;
    return el.scrollWidth - el.clientWidth > 2;
  }).map(el => el.className || el.tagName).slice(0, 6);
  const small = [...document.querySelectorAll('button, a.map-btn, input')].filter(el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.height < 42;
  }).map(el => (el.id || el.className) + ':' + Math.round(el.getBoundingClientRect().height)).slice(0, 8);
  return { vw, overflow, wide, clipped, small, bodyScroll: document.body.scrollHeight };
}"""


async def suite_H(browser):
    now = int(datetime.now().timestamp() * 1000)
    for width in (320, 360, 412):
        ctx = await make_ctx(browser, viewport={"width": width, "height": 780},
                                        device_scale_factor=2, locale="ko-KR")
        page = await ctx.new_page()
        await page.goto(BASE + "/", wait_until="load")
        await page.evaluate("""s => localStorage.setItem('pss.v1', JSON.stringify(s))""",
                            {"active": {"id": "lay", "floor": "지상", "pillar": "C-14",
                                        "tags": ["엘리베이터 앞", "무빙워크 옆"], "memo": "2번 출구 가까운 자리",
                                        "parkedAt": now - 95 * 60 * 1000, "photos": [],
                                        "gps": {"lat": 37.5665, "lng": 126.978, "acc": 9, "at": now},
                                        "freeMinutes": 120, "notified": False},
                             "history": [{"id": "h1", "floor": "B3", "pillar": "A-1", "tags": ["입구 근처"],
                                          "memo": "", "parkedAt": now - 86400000, "leftAt": now - 86000000,
                                          "photos": [], "gps": None, "freeMinutes": 30}]})
        await page.reload(wait_until="load")
        await page.wait_for_timeout(300)
        r = await page.evaluate(LAYOUT_JS)
        record(r["overflow"] <= 0, "%dpx 가로 넘침 없음" % width, r["overflow"])
        record(not r["wide"], "%dpx 화면 밖 요소 없음" % width, r["wide"])
        record(not r["clipped"], "%dpx 글자 잘림 없음" % width, r["clipped"])
        record(not r["small"], "%dpx 터치 타깃 42px 이상" % width, r["small"])
        # 히어로 큰 글씨 실제 크기
        sizes = await page.evaluate("""() => ({
           floor: parseFloat(getComputedStyle(document.getElementById('heroFloor')).fontSize),
           pillar: parseFloat(getComputedStyle(document.getElementById('heroPillar')).fontSize),
           body: parseFloat(getComputedStyle(document.body).fontSize)})""")
        record(sizes["floor"] >= 28 and sizes["pillar"] >= 30 and sizes["body"] >= 16,
               "%dpx 큰 글씨 크기" % width, sizes)
        # 폼 화면도 확인
        await page.click("#btnEdit")
        await page.wait_for_timeout(250)
        r2 = await page.evaluate(LAYOUT_JS)
        record(r2["overflow"] <= 0 and not r2["wide"], "%dpx 폼 화면 넘침 없음" % width,
               (r2["overflow"], r2["wide"]))
        record(not r2["small"], "%dpx 폼 터치 타깃 42px 이상" % width, r2["small"])
        if width == 320:
            await page.evaluate("""s => localStorage.setItem('pss.v1', JSON.stringify(s))""",
                                {"active": {"id": "long", "floor": "지하 6층 별관", "pillar": "B1-34번 기둥 앞",
                                            "tags": ["엘리베이터 앞", "무빙워크 옆", "입구 근처"],
                                            "memo": "주차장 입구에서 가장 안쪽, 기둥 옆 빈자리",
                                            "parkedAt": now - 300000, "photos": [],
                                            "gps": {"lat": 37.5665, "lng": 126.978, "acc": 25, "at": now},
                                            "freeMinutes": 30, "notified": False}, "history": []})
            await page.reload(wait_until="load")
            await page.wait_for_timeout(300)
            rl = await page.evaluate(LAYOUT_JS)
            record(rl["overflow"] <= 0 and not rl["wide"], "320px 긴 층·기둥 이름 넘침 없음",
                   (rl["overflow"], rl["wide"]))
            record(not rl["clipped"], "320px 긴 이름 글자 잘림 없음", rl["clipped"])
            await page.screenshot(path=os.path.join(BROWSER_DIR, "pss-long-text-320.png"), full_page=False)
        await ctx.close()


# ───────────────────────── I. 서비스 워커 ─────────────────────────
async def suite_I(browser):
    ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, locale="ko-KR")
    page = await ctx.new_page()
    await page.goto(BASE + "/", wait_until="load")
    ok = await page.evaluate("""() => navigator.serviceWorker.ready
        .then(r => !!r.active)
        .catch(() => false)""")
    record(ok is True, "I1 서비스 워커 활성화")
    cached = await page.evaluate("""() => caches.keys()""")
    record(any(k.startswith("pss-") for k in cached), "I2 캐시 생성", cached)
    files = await page.evaluate("""() => caches.keys()
        .then(ks => ks.find(k => k.startsWith('pss-')))
        .then(k => caches.open(k))
        .then(c => c.keys()).then(ks => ks.map(r => new URL(r.url).pathname))""")
    for need in ("/index.html", "/app.css", "/app.js", "/manifest.webmanifest", "/icons/icon-192.png",
                 "/vendor/leaflet.js", "/vendor/leaflet.css"):
        record(any(p.endswith(need) for p in files), "I3 캐시에 " + need, files)
    await page.wait_for_timeout(400)
    await ctx.set_offline(True)
    try:
        await page.reload(wait_until="load", timeout=15000)
        await page.wait_for_timeout(400)
        offline_ok = "주차 위치" in await page.inner_text("body")
    except Exception as e:  # noqa: BLE001
        offline_ok = False
        record(False, "I4 오프라인 재로드 예외", repr(e))
    record(offline_ok, "I4 오프라인에서도 앱이 열림")
    await ctx.set_offline(False)
    await ctx.close()


# ───────────────────── J. 스크린샷 + 오류 검사 ─────────────────────
async def suite_J(browser):
    now = int(datetime.now().timestamp() * 1000)
    errors = []
    ctx = await make_ctx(browser, viewport={"width": 360, "height": 740}, device_scale_factor=2,
                                    locale="ko-KR", timezone_id="Asia/Seoul")
    # 이 샌드박스의 fontconfig 기본 글꼴이 세리프라, Android 기본 글꼴(Noto Sans CJK KR)로 고정해
    # 실제 폰 화면과 같은 모습으로 캡처한다. (앱 CSS는 시스템 산세리프 스택을 쓴다)
    await ctx.add_init_script("""
        document.addEventListener('DOMContentLoaded', function () {
          var st = document.createElement('style');
          st.textContent = 'body,button,input,textarea{font-family:"Noto Sans CJK KR",sans-serif !important}';
          document.head.appendChild(st);
        });
    """)
    await ctx.grant_permissions(["geolocation"], origin=BASE)
    await ctx.set_geolocation(GEO)
    page = await ctx.new_page()
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append("pageerror: %s" % e))
    await page.goto(BASE + "/", wait_until="load")
    await page.wait_for_timeout(400)
    await page.screenshot(path=os.path.join(DOWNLOADS, "parking-spot-saver-v5-home-360.png"), full_page=False)

    await page.click('#floorChips .chip[data-floor="B2"]')
    await page.fill("#pillarInput", "C-14")
    await page.click('#tagChips .chip[data-tag="엘리베이터 앞"]')
    await page.fill("#memoInput", "2번 출구 가까운 자리")
    await page.locator("#btnCamera").scroll_into_view_if_needed()
    await page.wait_for_timeout(350)
    await page.screenshot(path=os.path.join(DOWNLOADS, "parking-spot-saver-form-360.png"))
    await page.set_input_files("#cameraInput", os.path.join(ASSETS, "photo1.jpg"))
    await page.wait_for_timeout(300)
    await page.click("#btnGps")
    await page.wait_for_timeout(700)
    await page.screenshot(path=os.path.join(DOWNLOADS, "parking-spot-saver-v5-captured-360.png"))
    await page.click('#timerChips .chip[data-min="120"]')
    await page.click("#btnSave")
    await page.wait_for_timeout(1200)
    # 주차 1시간 5분 전으로 바꿔 타이머가 보이도록
    await page.evaluate("""() => { const s = JSON.parse(localStorage.getItem('pss.v1'));
        s.active.parkedAt = Date.now() - 65 * 60 * 1000;
        s.history = [{ id: 'shot-h1', floor: 'B3', pillar: 'A-7', tags: ['입구 근처'], memo: '어제 점심때',
                       parkedAt: Date.now() - 26 * 60 * 60 * 1000, leftAt: Date.now() - 24 * 60 * 60 * 1000,
                       photos: [], gps: { lat: 35.1466, lng: 126.9012, acc: 0, at: Date.now(),
                                          source: 'map', placeName: '덕림빌딩 · 월산동', address: '광주광역시 남구 덕림중앙길' },
                       freeMinutes: 60 }];
        localStorage.setItem('pss.v1', JSON.stringify(s)); }""")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(700)
    await page.screenshot(path=os.path.join(DOWNLOADS, "parking-spot-saver-v5-saved-360.png"), full_page=False)
    await page.screenshot(path=os.path.join(BROWSER_DIR, "pss-saved-full-360.png"), full_page=True)
    record(not errors, "J1 콘솔 오류 없음", errors[:4])
    await ctx.close()


# ────────── K. 첫 화면 동선 (360×740, 스크롤 없이) · 사진만/GPS만 저장 ──────────
ABOVE_FOLD = [
    ("촬영", "#btnCamera"),
    ("앨범", "#btnGallery"),
    ("GPS", "#btnGps"),
    ("층 지상", '#floorChips .chip[data-floor="지상"]'),
    ("층 B1", '#floorChips .chip[data-floor="B1"]'),
    ("층 B2", '#floorChips .chip[data-floor="B2"]'),
    ("층 B3", '#floorChips .chip[data-floor="B3"]'),
    ("층 B4", '#floorChips .chip[data-floor="B4"]'),
    ("층 B5", '#floorChips .chip[data-floor="B5"]'),
    ("층 직접입력", '#floorChips .chip[data-floor="__custom"]'),
    ("저장 버튼", "#btnSave"),
]


async def suite_K(browser, photos):
    ctx = await make_ctx(browser, viewport={"width": 360, "height": 740}, device_scale_factor=2,
                                    locale="ko-KR", permissions=["geolocation"], geolocation=GEO)
    page = await ctx.new_page()
    await page.goto(BASE + "/", wait_until="load")
    await page.wait_for_timeout(320)
    record(await page.evaluate("() => window.scrollY") == 0, "K1 첫 화면 스크롤 위치 0")
    for label, sel in ABOVE_FOLD:
        box = await page.locator(sel).bounding_box()
        bottom = (box["y"] + box["height"]) if box else 10 ** 6
        record(bool(box) and box["y"] >= 0 and bottom <= 740,
               "K2 %s 스크롤 없이 첫 화면(y=%.0f~%.0f)" % (label, box["y"] if box else -1, bottom))
    # 빈 상태 배너는 화면을 적게 먹는다 (예전 250px → 70px 이하)
    hero_h = (await page.locator("#hero").bounding_box())["height"]
    record(hero_h <= 80, "K3 빈 상태 배너 높이 80px 이하", hero_h)

    # 사진만 찍고 바로 저장
    await page.set_input_files("#cameraInput", photos[0])
    await page.wait_for_timeout(260)
    record(await page.locator("#photoList .photo-thumb").count() == 1, "K4 촬영 즉시 썸네일")
    await page.click("#btnSave")
    await page.wait_for_timeout(900)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(bool(st) and st["active"] and st["active"]["floor"] == "", "K5 사진만으로 저장 (층 없이)")
    record(await page.locator("#heroPhotos .hero-photo").count() == 1, "K6 사진만 저장해도 히어로에 사진")
    record("사진으로 저장" in await page.inner_text("#hero"), "K7 히어로 문구", await page.inner_text("#heroFloor"))
    reset_note = await page.evaluate("() => document.getElementById('gpsStatus').textContent")
    record("최대 2장" in reset_note and "안 찍어도" in reset_note,
           "K7g 저장 후에도 사진 안내 문구가 돌아옴", reset_note)

    # 사진만 저장한 기록도 수정 화면이 정상으로 열린다 (층 없음 → 직접입력 오해 없음)
    await page.click("#btnEdit")
    await page.wait_for_timeout(220)
    record(await page.is_visible("#formCard"), "K7b 사진만 저장한 기록 수정 열림")
    record(await page.is_hidden("#floorCustom"), "K7c 층 없음 → 직접입력 칸 숨김")
    record(await page.locator('#floorChips .chip[aria-pressed="true"]').count() == 0, "K7d 선택된 층 칩 없음")
    await page.click("#btnSave")
    await page.wait_for_timeout(700)
    record(await page.locator("#heroPhotos .hero-photo").count() == 1, "K7e 수정 저장해도 사진 유지")
    await page.click("#btnExit")
    await page.wait_for_timeout(400)
    item = await page.inner_text(".history-item")
    record("사진으로 저장한 자리" in item and "사진 1장" in item,
           "K7f 사진만 저장한 기록은 기록 목록에 설명과 함께 표시", item)

    # GPS만 잡고 바로 저장
    await page.evaluate("() => localStorage.removeItem('pss.v1')")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(260)
    await page.click("#btnGps")
    await page.wait_for_timeout(650)
    record("ok" in (await page.get_attribute("#gpsStatus", "class") or ""), "K8 GPS 배지 성공 표시")
    await page.click("#btnSave")
    await page.wait_for_timeout(800)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(bool(st) and st["active"] and st["active"]["gps"] is not None, "K9 GPS만으로 저장 (층·기둥 없이)")
    record(await page.locator(".map-btn").count() == 3, "K10 GPS만 저장 → 지도 3개 바로 표시")
    record("GPS로 저장" in await page.inner_text("#hero"), "K11 히어로 문구", await page.inner_text("#heroFloor"))

    # 저장 후에도 상단 고정 저장 버튼은 폼이 접히면 사라진다
    record(await page.is_hidden("#formCard"), "K12 저장 후 폼·저장 버튼 접힘")

    # 사진 썸네일 아래 GPS 배지가 버튼 바로 아래에 붙어 있는지 (세로 순서)
    await page.evaluate("() => localStorage.removeItem('pss.v1')")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(260)
    cap = await page.locator("#btnCamera").bounding_box()
    floor_box = await page.locator('#floorChips .chip[data-floor="지상"]').bounding_box()
    record(cap["y"] + cap["height"] < floor_box["y"], "K13 촬영 → 층 순서(위→아래 동선)")
    save_box = await page.locator("#btnSave").bounding_box()
    record(save_box["height"] >= 52, "K14 저장 버튼 큰 터치 영역", save_box["height"])
    await page.close()
    await ctx.close()


# ───── L. 버튼 확대 · 위→아래 세로 배치 (v1.2.0) ─────
SIZES_JS = """() => {
  const lines = el => { const r = document.createRange(); r.selectNodeContents(el);
    return [...r.getClientRects()].length; };
  const one = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return {x:Math.round(r.x), y:Math.round(r.y), w:Math.round(r.width), h:Math.round(r.height),
            font:Math.round(parseFloat(cs.fontSize) * 10) / 10, lines:lines(el),
            text:(el.innerText || '').replace(/\\n/g, '/').trim()}; };
  const m = sel => { const el = document.querySelector(sel); return el ? one(el) : null; };
  const list = sel => [...document.querySelectorAll(sel)].map(one);
  const labelFit = [...document.querySelectorAll('.cap-btn')].map(b => {
    const l = b.querySelector('.cap-label'); if (!l) return {text: '', ok: false};
    const lb = l.getBoundingClientRect(), bb = b.getBoundingClientRect();
    return {text: l.textContent, ok: lb.right <= bb.right - 1 && lb.left >= bb.left + 1};
  });
  return {camera: m('#btnCamera'), gallery: m('#btnGallery'), gps: m('#btnGps'), save: m('#btnSave'),
          pillar: m('#pillarInput'), field: m('#memoInput'),
          floors: list('#floorChips .chip'), timer: list('#timerChips .chip'), tags: list('#tagChips .chip'),
          maps: list('.map-btn'), actions: list('.hero-actions .btn'), hist: list('.history-actions .btn'),
          heroEdit: m('#btnEdit'), labelFit};
}"""


async def suite_L(browser):
    now = int(datetime.now().timestamp() * 1000)
    for W in (360, 320):
        ctx = await make_ctx(browser, viewport={"width": W, "height": 740}, device_scale_factor=2,
                                        locale="ko-KR")
        page = await ctx.new_page()
        await page.goto(BASE + "/", wait_until="load")
        await page.evaluate("() => localStorage.clear()")
        await page.reload(wait_until="load")
        await page.wait_for_timeout(280)
        s = await page.evaluate(SIZES_JS)
        cam, gal, gps, save = s["camera"], s["gallery"], s["gps"], s["save"]

        # 1) 촬영 → 앨범 → GPS 순서로 위에서 아래로 한 줄씩
        record(gal["y"] >= cam["y"] + cam["h"], "L1 %dpx 촬영이 앨범보다 위" % W, (cam["y"], cam["h"], gal["y"]))
        record(gps["y"] >= gal["y"] + gal["h"], "L2 %dpx 앨범이 GPS보다 위" % W, (gal["y"], gal["h"], gps["y"]))
        record(min(cam["w"], gal["w"], gps["w"]) >= int(W * 0.65), "L3 %dpx 촬영·앨범·GPS 풀폭 넓이" % W,
               (cam["w"], gal["w"], gps["w"]))
        record(cam["h"] >= 62 and cam["font"] >= 20, "L4 %dpx 촬영 버튼 큼(높이·글씨)" % W, (cam["h"], cam["font"]))
        record(gal["h"] >= 56 and gal["font"] >= 18, "L5 %dpx 앨범 버튼 큼" % W, (gal["h"], gal["font"]))
        record(gps["h"] >= 56 and gps["font"] >= 18, "L6 %dpx GPS 버튼 큼" % W, (gps["h"], gps["font"]))
        record(all(l["ok"] for l in s["labelFit"]), "L7 %dpx 촬영·앨범·GPS 글자가 버튼 안에 들어감" % W,
               s["labelFit"])

        # 2) 층: 4칸 그리드, 글씨 한 줄
        floors = s["floors"]
        record(len(floors) == 7, "L8 %dpx 층 버튼 7개" % W, len(floors))
        record(all(f["h"] >= 52 and f["font"] >= 16.5 for f in floors), "L9 %dpx 층 버튼 큼(높이·글씨)" % W,
               [(f["text"], f["h"], f["font"]) for f in floors])
        record(len({f["x"] for f in floors}) == 4, "L10 %dpx 층 버튼 4칸 그리드" % W,
               sorted({f["x"] for f in floors}))
        record(len({f["y"] for f in floors}) <= 3, "L11 %dpx 층 버튼 3줄 안에 모두" % W,
               sorted({f["y"] for f in floors}))
        record(all(f["lines"] == 1 for f in floors), "L12 %dpx 층 버튼 글씨 한 줄" % W,
               [(f["text"], f["lines"]) for f in floors])

        # 3) 무료주차·빠른 표시 칩
        record(all(c["h"] >= 52 and c["font"] >= 16.5 for c in s["timer"]), "L13 %dpx 무료주차 칩 큼" % W,
               [(c["text"], c["h"], c["font"]) for c in s["timer"]])
        record(all(c["lines"] == 1 for c in s["timer"]), "L14 %dpx 무료주차 칩 글씨 한 줄" % W,
               [(c["text"], c["lines"]) for c in s["timer"]])
        record(all(c["h"] >= 52 and c["font"] >= 16 for c in s["tags"]), "L15 %dpx 빠른 표시 칩 큼" % W,
               [(c["text"], c["h"], c["font"]) for c in s["tags"]])
        record(all(c["lines"] == 1 for c in s["tags"]), "L16 %dpx 빠른 표시 글씨 한 줄" % W,
               [(c["text"], c["lines"]) for c in s["tags"]])

        # 4) 입력칸·저장 버튼
        record(s["pillar"]["h"] >= 66 and s["field"]["h"] >= 56, "L17 %dpx 입력칸 큼" % W,
               (s["pillar"]["h"], s["field"]["h"]))
        record(save["h"] >= 60 and save["font"] >= 19, "L18 %dpx 저장 버튼 큼(높이·글씨)" % W,
               (save["h"], save["font"]))

        # 5) 저장된 화면: 지도·공유·출차·기록 버튼
        await page.evaluate("""s => localStorage.setItem('pss.v1', JSON.stringify(s))""",
                            {"active": {"id": "l1", "floor": "B2", "pillar": "C-14", "tags": ["엘리베이터 앞"],
                                        "memo": "", "parkedAt": now - 60000, "photos": [],
                                        "gps": {"lat": 37.5665, "lng": 126.978, "acc": 9, "at": now},
                                        "freeMinutes": 120, "notified": False},
                             "history": [{"id": "l0", "floor": "B3", "pillar": "A-7", "tags": [],
                                          "memo": "", "parkedAt": now - 86400000, "leftAt": now - 86000000,
                                          "photos": [], "gps": None, "freeMinutes": None}]})
        await page.reload(wait_until="load")
        await page.wait_for_timeout(400)
        s = await page.evaluate(SIZES_JS)
        record(all(m["h"] >= 54 and m["font"] >= 16 for m in s["maps"]), "L19 %dpx 지도 버튼 큼" % W,
               [(m["text"], m["h"], m["font"]) for m in s["maps"]])
        record(all(m["lines"] == 1 for m in s["maps"]), "L20 %dpx 지도 버튼 글씨 한 줄" % W,
               [(m["text"], m["lines"]) for m in s["maps"]])
        record(all(a["h"] >= 60 and a["font"] >= 18 for a in s["actions"]), "L21 %dpx 공유·출차 버튼 큼" % W,
               [(a["text"], a["h"], a["font"]) for a in s["actions"]])
        record(all(h["h"] >= 50 and h["font"] >= 16.5 for h in s["hist"]), "L22 %dpx 다시주차·삭제 버튼 큼" % W,
               [(h["text"], h["h"], h["font"]) for h in s["hist"]])
        record(all(h["lines"] == 1 for h in s["hist"]), "L23 %dpx 다시주차·삭제 글씨 한 줄" % W,
               [(h["text"], h["lines"]) for h in s["hist"]])
        record(s["heroEdit"]["h"] >= 46 and s["heroEdit"]["font"] >= 16, "L24 %dpx 위치 수정 버튼 큼" % W,
               (s["heroEdit"]["h"], s["heroEdit"]["font"]))
        await ctx.close()


# ────────── M. 위치 이름(역지오코딩) · 지도에서 위치 고르기 (v1.3.0) ──────────
SHARE_STUB = """
    window.__shared = null;
    navigator.share = function (data) { window.__shared = data; return Promise.resolve(); };
"""

MAP_BOX_JS = """() => {
  const de = document.documentElement;
  const sheet = document.querySelector('.map-sheet').getBoundingClientRect();
  const canvas = document.querySelector('#mapCanvas').getBoundingClientRect();
  return {overflow: de.scrollWidth - de.clientWidth,
          vw: window.innerWidth,
          left: Math.round(sheet.left), right: Math.round(sheet.right),
          canvasW: Math.round(canvas.width), canvasH: Math.round(canvas.height)};
}"""


async def suite_M(browser):
    # ── 지도에서 위치 고르기 ──
    EXTERNAL_LOG.clear()
    errors = []
    ctx = await make_ctx(browser, viewport={"width": 360, "height": 740}, device_scale_factor=2,
                         locale="ko-KR", timezone_id="Asia/Seoul")
    page = await ctx.new_page()
    await page.add_init_script(SHARE_STUB)
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append("pageerror: %s" % e))
    await page.goto(BASE + "/", wait_until="load")
    await page.evaluate("() => localStorage.clear()")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(300)

    gps_box = await page.locator("#btnGps").bounding_box()
    map_box = await page.locator("#btnMapPick").bounding_box()
    record(bool(map_box) and map_box["y"] >= gps_box["y"] + gps_box["height"] - 1,
           "M1 지도 버튼이 GPS 버튼 바로 아래", (gps_box, map_box))
    record(bool(map_box) and map_box["width"] >= 360 * 0.65 and map_box["height"] >= 56,
           "M1b 지도 버튼 풀폭·큰 높이", map_box)
    label = await page.inner_text("#btnMapPick")
    record("🗺️" in label and "지도에서 위치 고르기" in label, "M1c 지도 버튼 라벨", label)

    await page.click("#btnMapPick")
    await page.wait_for_timeout(1100)
    record(await page.is_visible("#mapModal"), "M2 지도 모달 열림")
    record(await page.locator("#mapCanvas.leaflet-container").count() == 1, "M2b Leaflet 지도 초기화")
    tiles = await page.evaluate("() => document.querySelectorAll('#mapCanvas img.leaflet-tile').length")
    record(tiles > 0, "M2c 지도 타일 표시", tiles)
    record(await page.locator("#mapCanvas .pss-pin-dot").count() == 1, "M2d 고른 자리 핀 표시")
    place = await page.inner_text("#mapPlace")
    record("덕림빌딩" in place and "월산동" in place, "M3 지도 중심 위치 이름 표시", place)
    addr = await page.inner_text("#mapAddr")
    record("전남광주통합특별시" in addr and "남구" in addr and "덕림중앙길" in addr,
           "M3b 도로명 주소·좌표 표시", addr)
    record("이 위치로 정하기" in await page.inner_text("#btnMapApply"), "M3c 적용 버튼 라벨")
    record("현재 위치로" in await page.inner_text("#btnMapLocate"), "M3d 현재 위치로 버튼")
    await page.screenshot(path=os.path.join(DOWNLOADS, "parking-spot-saver-v5-map-360.png"))

    # 지도를 다른 곳으로 눌러 자리 바꾸기 → 이름도 그 자리 기준으로 다시 찾는다
    box = await page.locator("#mapCanvas").bounding_box()
    await page.mouse.click(box["x"] + box["width"] * 0.35, box["y"] + box["height"] * 0.35)
    await page.wait_for_timeout(1800)
    record("덕림빌딩" in await page.inner_text("#mapPlace"), "M4 지도 탭 후 위치 이름 갱신",
           await page.inner_text("#mapPlace"))
    await page.click("#btnMapApply")
    await page.wait_for_timeout(500)
    record(await page.is_hidden("#mapModal"), "M4b 적용 후 지도 닫힘")
    record(await page.is_visible("#placeBox"), "M4c 적용 후 위치 이름 칸 표시")
    record("덕림빌딩 · 월산동" in await page.inner_text("#placeName"), "M4d 적용한 이름 표시",
           await page.inner_text("#placeName"))
    st_hint = await page.inner_text("#gpsStatus")
    record("지도에서" in st_hint, "M4e 지도에서 정한 위치 안내", st_hint)

    await page.click("#btnSave")
    await page.wait_for_timeout(600)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    gps = st["active"]["gps"]
    record(gps and gps.get("placeName") == "덕림빌딩 · 월산동", "M5 저장된 기록에 위치 이름", gps)
    record(gps and gps.get("source") == "map", "M5b 지도에서 고른 위치로 저장", gps)
    record(gps and (abs(gps["lat"] - 35.1466) > 1e-4 or abs(gps["lng"] - 126.9012) > 1e-4),
           "M5c 탭한 지점 좌표로 저장(처음 중심과 다름)", gps)
    hero = await page.inner_text("#hero")
    record("📍 덕림빌딩 · 월산동" in hero, "M6 히어로 카드에 위치 이름", hero[:120])

    await page.click("#btnShare")
    await page.wait_for_timeout(400)
    shared = await page.evaluate("() => window.__shared && window.__shared.text")
    record(bool(shared) and "위치: 덕림빌딩 · 월산동" in shared, "M7 공유 문구에 위치 이름", shared)

    await page.click("#btnExit")
    await page.wait_for_timeout(500)
    item = await page.inner_text(".history-item")
    record("덕림빌딩 · 월산동" in item, "M8 최근 기록에 위치 이름", item)

    # 지도 닫기 (닫기 버튼 · Escape)
    await page.click("#btnMapPick")
    await page.wait_for_timeout(500)
    record(await page.is_visible("#mapModal"), "M9 지도 다시 열림")
    await page.click("#btnMapClose")
    await page.wait_for_timeout(250)
    record(await page.is_hidden("#mapModal"), "M9b 닫기 버튼으로 지도 닫힘")
    await page.click("#btnMapPick")
    await page.wait_for_timeout(350)
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(200)
    record(await page.is_hidden("#mapModal"), "M9c Escape로 지도 닫힘")
    record(not errors, "M10 지도 사용 중 콘솔 오류 없음", errors[:4])
    await ctx.close()

    # ── GPS 위치 잡기 → 이름 자동 표시 · 이름 고치기 ──
    ctx = await make_ctx(browser, viewport={"width": 360, "height": 740}, device_scale_factor=2,
                         locale="ko-KR", permissions=["geolocation"], geolocation=GEO)
    page = await ctx.new_page()
    await page.goto(BASE + "/", wait_until="load")
    await page.evaluate("() => localStorage.clear()")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(260)
    await page.click("#btnGps")
    await page.wait_for_timeout(1400)
    status = await page.inner_text("#gpsStatus")
    record("덕림빌딩" in status, "M11 GPS 위치 이름이 상태 줄에 표시", status)
    record("정확도 ±12m" in status, "M11b 정확도 함께 표시", status)
    record(await page.is_visible("#placeBox"), "M11c 위치 이름 칸 표시")
    record(await page.inner_text("#placeName") == "덕림빌딩 · 월산동", "M11d 이름 표시",
           await page.inner_text("#placeName"))
    record("전남광주통합특별시 남구 덕림중앙길" in await page.inner_text("#placeAddr"), "M11e 도로명 주소 표시",
           await page.inner_text("#placeAddr"))
    record(EXTERNAL_LOG.count("nominatim") >= 1 and "overpass" not in EXTERNAL_LOG,
           "M11f 위치 이름은 Nominatim 한 곳에서만 조회", EXTERNAL_LOG)

    # 이름 고치기
    await page.click("#btnPlaceEdit")
    await page.wait_for_timeout(200)
    record(await page.is_visible("#placeNameInput"), "M12 이름 고치기 입력칸")
    await page.fill("#placeNameInput", "우리 아파트 지하 2층")
    await page.wait_for_timeout(200)
    record(await page.inner_text("#placeName") == "우리 아파트 지하 2층", "M12b 고친 이름 즉시 반영",
           await page.inner_text("#placeName"))
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(150)
    await page.click("#btnSave")
    await page.wait_for_timeout(600)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(st["active"]["gps"].get("placeName") == "우리 아파트 지하 2층", "M12c 고친 이름으로 저장",
           st["active"]["gps"])
    record("우리 아파트 지하 2층" in await page.inner_text("#hero"), "M12d 히어로에 고친 이름")
    await ctx.close()

    # ── 역지오코딩 실패 시: 좌표만 저장되고 이름은 안내만 ──
    ctx = await browser.new_context(viewport={"width": 360, "height": 740}, locale="ko-KR",
                                    permissions=["geolocation"], geolocation=GEO)
    await install_mocks(ctx, mode="fail")
    page = await ctx.new_page()
    page_errors = []
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    await page.goto(BASE + "/", wait_until="load")
    await page.evaluate("() => localStorage.clear()")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(260)
    await page.click("#btnGps")
    await page.wait_for_timeout(1600)
    status = await page.inner_text("#gpsStatus")
    record("위치 이름은 못 찾았어요" in status and "정확도" in status, "M13 이름 못 찾아도 GPS 안내 유지", status)
    record(await page.is_hidden("#placeBox"), "M13b 이름이 없으면 이름 칸 숨김")
    await page.click("#btnSave")
    await page.wait_for_timeout(600)
    st = await page.evaluate("() => JSON.parse(localStorage.getItem('pss.v1'))")
    record(bool(st) and st["active"] and st["active"]["gps"] is not None, "M13c 이름 없이도 좌표 저장")
    record(await page.locator(".map-btn").count() == 3, "M13d 이름 없이도 지도 3개")
    record(not page_errors, "M13e 이름 조회 실패가 앱 오류로 이어지지 않음", page_errors[:3])
    await ctx.close()

    # ── 320 / 360 / 412px: 지도 화면 가로 넘침 없음 ──
    for W in (320, 360, 412):
        ctx = await make_ctx(browser, viewport={"width": W, "height": 740}, device_scale_factor=2,
                             locale="ko-KR")
        page = await ctx.new_page()
        await page.goto(BASE + "/", wait_until="load")
        await page.evaluate("() => localStorage.clear()")
        await page.reload(wait_until="load")
        await page.wait_for_timeout(240)
        await page.click("#btnMapPick")
        await page.wait_for_timeout(900)
        r = await page.evaluate(MAP_BOX_JS)
        record(r["overflow"] <= 0, "M14 %dpx 지도 화면 가로 넘침 없음" % W, r["overflow"])
        record(r["left"] >= -1 and r["right"] <= r["vw"] + 1, "M14b %dpx 지도 시트가 화면 안" % W, r)
        record(r["canvasW"] >= min(W - 24, 296) and r["canvasH"] >= 160,
               "M14c %dpx 지도 크기 확보" % W, r)
        if W == 320:
            await page.screenshot(path=os.path.join(BROWSER_DIR, "pss-map-320.png"))
        await ctx.close()

    # ── 320px에 긴 위치 이름을 저장해도 넘치지 않는다 ──
    now = int(datetime.now().timestamp() * 1000)
    ctx = await make_ctx(browser, viewport={"width": 320, "height": 740}, device_scale_factor=2,
                         locale="ko-KR")
    page = await ctx.new_page()
    await page.goto(BASE + "/", wait_until="load")
    await page.evaluate("""s => localStorage.setItem('pss.v1', JSON.stringify(s))""",
                        {"active": {"id": "mp", "floor": "B2", "pillar": "C-14", "tags": [], "memo": "",
                                    "parkedAt": now - 120000, "photos": [],
                                    "gps": {"lat": 35.1466, "lng": 126.9012, "acc": 0, "at": now,
                                            "source": "map", "placeName": "전남광주통합특별시 남구 월산동 덕림중앙길 대형주차장",
                                            "address": "광주광역시 남구 월산동 덕림중앙길 123"},
                                    "freeMinutes": None, "notified": False}, "history": []})
    await page.reload(wait_until="load")
    await page.wait_for_timeout(350)
    rl = await page.evaluate(LAYOUT_JS)
    record(rl["overflow"] <= 0 and not rl["wide"], "M15 320px 긴 위치 이름 넘침 없음",
           (rl["overflow"], rl["wide"]))
    await ctx.close()

    # ── 건물·시설 이름이 없는 좌표는 '동네 · 도로명'으로 ──
    ctx = await make_ctx(browser, mocks="road", viewport={"width": 360, "height": 740},
                         locale="ko-KR", permissions=["geolocation"], geolocation=GEO)
    page = await ctx.new_page()
    await page.goto(BASE + "/", wait_until="load")
    await page.evaluate("() => localStorage.clear()")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(240)
    await page.click("#btnGps")
    await page.wait_for_timeout(1400)
    name = await page.inner_text("#placeName")
    record(name == "월산동 · 덕림중앙길", "M16 건물명이 없으면 동네 · 도로명으로 표시", name)
    addr = await page.inner_text("#placeAddr")
    record("전남광주통합특별시" in addr and "남구" in addr and "덕림중앙길" in addr,
           "M16b 도로명 주소 조합", addr)
    await page.click("#btnSave")
    await page.wait_for_timeout(500)
    record("월산동 · 덕림중앙길" in await page.inner_text("#hero"), "M16c 히어로에 동네 · 도로명")
    await ctx.close()


NAV_BOX_JS = """() => {
  const de = document.documentElement;
  const sheet = document.querySelector('#navSheet').getBoundingClientRect();
  const btns = [...document.querySelectorAll('.nav-btn')].map(a => {
      const r = a.getBoundingClientRect();
      const cs = getComputedStyle(a);
      return {text: (a.textContent || '').trim(), h: Math.round(r.height),
              w: Math.round(r.width), font: Math.round(parseFloat(cs.fontSize) * 10) / 10};
  });
  return {overflow: de.scrollWidth - de.clientWidth, vw: window.innerWidth,
          left: Math.round(sheet.left), right: Math.round(sheet.right),
          top: Math.round(sheet.top), bottom: Math.round(sheet.bottom), btns};
}"""


async def suite_N(browser):
    now = int(datetime.now().timestamp() * 1000)
    errors = []
    ctx = await make_ctx(browser, viewport={"width": 360, "height": 740}, device_scale_factor=2,
                         locale="ko-KR", timezone_id="Asia/Seoul",
                         permissions=["geolocation"], geolocation=GEO)
    page = await ctx.new_page()
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append("pageerror: %s" % e))
    await page.goto(BASE + "/", wait_until="load")
    await page.evaluate("() => localStorage.clear()")
    await page.reload(wait_until="load")
    await page.wait_for_timeout(300)

    # ── 버전 표시 ──
    record(await page.inner_text("#versionLabel") == "v1.4.0", "N0 화면 버전 v1.4.0",
           await page.inner_text("#versionLabel"))
    record("v=1.4.0" in (await page.get_attribute('script[src*="app.js"]', "src") or ""),
           "N0b app.js 캐시 갱신 주소(v=1.4.0)", await page.get_attribute('script[src*="app.js"]', "src"))
    record("v=1.4.0" in (await page.get_attribute('link[href*="app.css"]', "href") or ""),
           "N0c app.css 캐시 갱신 주소(v=1.4.0)")

    # ── N1: 저장하자마자 최근 기록 맨 위에 '주차 중' ──
    await page.click('#floorChips .chip[data-floor="B2"]')
    await page.fill("#pillarInput", "C-14")
    await page.click("#btnGps")
    await page.wait_for_timeout(900)
    await page.click("#btnSave")
    await page.wait_for_timeout(700)
    record(await page.locator(".history-item").count() == 1, "N1 저장 직후 최근 기록에 1건",
           await page.locator(".history-item").count())
    record(await page.inner_text("#historyCount") == "1", "N1b 기록 개수에 주차 중 포함",
           await page.inner_text("#historyCount"))
    record(await page.is_hidden("#historyEmpty"), "N1c 기록이 있으면 빈 안내 숨김")
    first = page.locator(".history-item").first
    first_txt = await first.inner_text()
    record("주차 중" in first_txt, "N1d 맨 위 항목에 '주차 중' 배지", first_txt)
    record(await first.locator(".live-badge").count() == 1, "N1e 주차 중 배지 요소")
    record("C-14" in first_txt and "B2" in first_txt, "N1f 주차 중 항목에 층·기둥", first_txt)
    record("덕림빌딩" in first_txt, "N1g 주차 중 항목에 위치 이름", first_txt)
    record(await first.locator('.history-actions').count() == 0 and
           await first.locator('[data-act="reuse"]').count() == 0 and
           await first.locator('[data-act="del"]').count() == 0,
           "N1h 주차 중 항목에는 다시주차·삭제 버튼 없음")
    record(await first.locator('[data-act="nav"]').count() == 1, "N1i GPS로 저장한 항목은 누를 수 있음")
    record("누르면 지도 안내" in first_txt, "N1j 누르면 지도 안내 힌트", first_txt)
    record(await page.is_visible(".history-item.is-active"), "N1k 주차 중 항목 강조 표시")

    # ── N2: 위치 수정 → 주차 중 항목이 즉시 따라온다 ──
    await page.click("#btnEdit")
    await page.wait_for_timeout(200)
    await page.click('#floorChips .chip[data-floor="B3"]')
    await page.fill("#pillarInput", "D-9")
    await page.click("#btnSave")
    await page.wait_for_timeout(600)
    first_txt = await page.locator(".history-item").first.inner_text()
    record("D-9" in first_txt and "B3" in first_txt, "N2 위치 수정이 기록에 바로 반영", first_txt)
    record("C-14" not in first_txt, "N2b 수정 전 기둥은 기록에서 사라짐", first_txt)
    record(await page.locator(".history-item").count() == 1, "N2c 수정은 기록을 늘리지 않음")

    # ── N3: GPS 기록을 누르면 지도 고르기 창 ──
    await page.locator('.history-item [data-act="nav"]').first.click()
    await page.wait_for_timeout(250)
    record(await page.is_visible("#navModal"), "N3 기록을 누르면 지도 고르기 창 열림")
    title = await page.inner_text("#navTitle")
    record(title == "어떤 지도로 안내받을까요?", "N3b 창 제목", title)
    spot = await page.inner_text("#navSpot")
    record("덕림빌딩" in spot, "N3c 창에 장소 이름", spot)
    spot_meta = await page.inner_text("#navSpotMeta")
    record("D-9" in spot_meta and "B3" in spot_meta, "N3d 창에 층·기둥", spot_meta)
    hrefs = await page.evaluate("""() => ['navKakao','navNaver','navGoogle']
        .map(id => document.getElementById(id).getAttribute('href'))""")
    record(any("map.kakao.com" in h for h in hrefs), "N3e 카카오맵 링크", hrefs)
    record(any("map.naver.com" in h for h in hrefs), "N3f 네이버지도 링크", hrefs)
    record(any("google.com/maps" in h for h in hrefs), "N3g 구글지도 링크", hrefs)
    record(all("37.5665" in h and "126.978" in h for h in hrefs), "N3h 링크에 기록의 좌표", hrefs)
    labels = await page.inner_text(".nav-actions")
    record("카카오맵으로 안내" in labels and "네이버지도로 안내" in labels and "구글지도로 안내" in labels,
           "N3i 지도 버튼 한글 라벨", labels)
    targets = await page.evaluate("""() => [...document.querySelectorAll('.nav-btn')].map(a => a.target)""")
    record(all(t == "_blank" for t in targets), "N3j 지도 링크 새 창 열기")
    record((await page.inner_text("#btnNavClose")).strip() == "닫기", "N3k 닫기 버튼")

    # ── N4: 세 가지 닫기 (닫기 버튼 · 배경 · Escape) ──
    await page.click("#btnNavClose")
    await page.wait_for_timeout(200)
    record(await page.is_hidden("#navModal"), "N4 닫기 버튼으로 닫힘")
    await page.locator('.history-item [data-act="nav"]').first.click()
    await page.wait_for_timeout(200)
    await page.mouse.click(180, 60)
    await page.wait_for_timeout(200)
    record(await page.is_hidden("#navModal"), "N4b 배경을 누르면 닫힘")
    await page.locator('.history-item [data-act="nav"]').first.click()
    await page.wait_for_timeout(200)
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(200)
    record(await page.is_hidden("#navModal"), "N4c Escape로 닫힘")

    # ── N5: 지도를 고르면 창이 닫힌다 (링크 이동은 막고 확인) ──
    await page.locator('.history-item [data-act="nav"]').first.click()
    await page.wait_for_timeout(200)
    await page.evaluate("""() => { document.getElementById('navKakao')
        .addEventListener('click', e => e.preventDefault()); }""")
    await page.click("#navKakao")
    await page.wait_for_timeout(250)
    record(await page.is_hidden("#navModal"), "N5 지도 링크를 누르면 창이 닫힘")

    # ── N6: 출차 완료 → 주차 중이 기록으로 넘어가고 중복 없음 ──
    await page.click("#btnExit")
    await page.wait_for_timeout(500)
    record(await page.locator(".history-item").count() == 1, "N6 출차 후 기록 1건(중복 없음)",
           await page.locator(".history-item").count())
    record(await page.inner_text("#historyCount") == "1", "N6b 출차 후 개수 그대로 1",
           await page.inner_text("#historyCount"))
    item = await page.locator(".history-item").first.inner_text()
    record("주차 중" not in item, "N6c 출차하면 '주차 중' 배지 사라짐", item)
    record(await page.locator('.history-item [data-act="reuse"]').count() == 1 and
           await page.locator('.history-item [data-act="del"]').count() == 1,
           "N6d 지난 기록에는 다시주차·삭제 버튼")
    record(not await page.is_visible("#historyEmpty"), "N6e 출차 후에도 기록이 있으면 빈 안내 숨김")
    record(await page.locator('.history-item [data-act="nav"]').count() == 1,
           "N6f 지난 GPS 기록도 눌러서 지도 안내")

    # ── N7: 주차 중 + 지난 기록이 함께 있을 때 순서·개수 ──
    await set_state(page, {
        "active": {"id": "a-now", "floor": "B1", "pillar": "A-2", "tags": [], "memo": "",
                   "parkedAt": now - 300000, "photos": [],
                   "gps": {"lat": 35.1466, "lng": 126.9012, "acc": 8, "at": now,
                           "source": "gps", "placeName": "덕림빌딩 · 월산동"},
                   "freeMinutes": None, "notified": False},
        "history": [
            {"id": "h-gps", "floor": "B3", "pillar": "A-7", "tags": [], "memo": "",
             "parkedAt": now - 86400000, "leftAt": now - 86000000, "photos": [],
             "gps": {"lat": 35.15, "lng": 126.9, "acc": 0, "at": now, "source": "map",
                     "placeName": "덕림빌딩 · 월산동"}, "freeMinutes": None},
            {"id": "h-nogps", "floor": "B4", "pillar": "E-3", "tags": ["입구 근처"], "memo": "",
             "parkedAt": now - 172800000, "leftAt": now - 172000000, "photos": [],
             "gps": None, "freeMinutes": None}]})
    await page.wait_for_timeout(350)
    items = page.locator(".history-item")
    record(await items.count() == 3, "N7 주차 중 + 지난 기록 2건 = 3건", await items.count())
    record(await page.inner_text("#historyCount") == "3", "N7b 개수 배지 3",
           await page.inner_text("#historyCount"))
    record(await items.nth(0).get_attribute("data-id") == "a-now", "N7c 주차 중이 맨 위",
           await items.nth(0).get_attribute("data-id"))
    record("주차 중" in await items.nth(0).inner_text(), "N7d 맨 위 항목이 주차 중")
    record(await items.nth(2).locator('[data-act="nav"]').count() == 0,
           "N7e GPS가 없는 기록은 누를 수 없음")
    record(await items.nth(2).locator('.history-hint').count() == 0,
           "N7f GPS가 없으면 지도 안내 힌트도 없음")
    await items.nth(2).locator('.history-open').click()
    await page.wait_for_timeout(250)
    record(await page.is_hidden("#navModal"), "N7g GPS 없는 기록을 눌러도 창은 안 열림")
    record(await items.nth(1).locator('[data-act="nav"]').count() == 1,
           "N7h 지난 GPS 기록은 누를 수 있음")
    await items.nth(0).locator('[data-act="nav"]').click()
    await page.wait_for_timeout(250)
    record(await page.is_visible("#navModal"), "N7i 주차 중 항목도 눌러서 지도 안내")
    meta_spot = await page.inner_text("#navSpotMeta")
    record("주차 중" in meta_spot and "A-2" in meta_spot, "N7j 주차 중 안내 문구", meta_spot)
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(200)

    # ── N7k: 층만 있는 기록은 층 이름을 두 번 쓰지 않는다 ──
    await set_state(page, {"active": None, "history": [
        {"id": "hf", "floor": "B4", "pillar": "", "tags": [], "memo": "",
         "parkedAt": now - 3600000, "leftAt": now - 3500000, "photos": [], "gps": None, "freeMinutes": None}]})
    await page.wait_for_timeout(300)
    t1 = await page.locator(".history-item").first.inner_text()
    record(t1.count("B4") == 1, "N7k 층만 있는 기록은 층 이름을 한 번만", t1)

    # ── N8: 지도 고르기 창 레이아웃 (320 / 360 / 412) ──
    for W in (320, 360, 412):
        c2 = await make_ctx(browser, viewport={"width": W, "height": 740}, device_scale_factor=2,
                            locale="ko-KR", timezone_id="Asia/Seoul")
        p2 = await c2.new_page()
        await p2.goto(BASE + "/", wait_until="load")
        await p2.evaluate("""s => localStorage.setItem('pss.v1', JSON.stringify(s))""",
                          {"active": None, "history": [
                              {"id": "nav1", "floor": "B2", "pillar": "C-14", "tags": [], "memo": "",
                               "parkedAt": now - 7200000, "leftAt": now - 3600000, "photos": [],
                               "gps": {"lat": 35.1466, "lng": 126.9012, "acc": 0, "at": now,
                                       "source": "map", "placeName": "덕림빌딩 · 월산동",
                                       "address": "광주광역시 남구 덕림중앙길 123"},
                               "freeMinutes": 60}]})
        await p2.reload(wait_until="load")
        await p2.wait_for_timeout(300)
        await p2.locator('.history-item [data-act="nav"]').first.click()
        await p2.wait_for_timeout(300)
        r = await p2.evaluate(NAV_BOX_JS)
        record(r["overflow"] <= 0, "N8 %dpx 지도 안내 창 가로 넘침 없음" % W, r["overflow"])
        record(r["left"] >= -1 and r["right"] <= r["vw"] + 1 and r["bottom"] <= 740,
               "N8b %dpx 안내 시트가 화면 안" % W, r)
        record(len(r["btns"]) == 3 and all(b["h"] >= 56 and b["font"] >= 17 and b["w"] >= min(W - 60, 260)
                                            for b in r["btns"]),
               "N8c %dpx 지도 버튼 큼(높이·글씨·넓이)" % W, r["btns"])
        rec = await p2.evaluate(LAYOUT_JS)
        record(rec["overflow"] <= 0, "N8d %dpx 안내 창 열린 화면 가로 넘침 없음" % W, rec["overflow"])
        await c2.close()

    # ── N9: 스크린샷 (기록 목록 · 지도 안내 창) ──
    await set_state(page, {
        "active": {"id": "shot-a", "floor": "B2", "pillar": "C-14", "tags": ["엘리베이터 앞"],
                   "memo": "2번 출구 가까운 자리", "parkedAt": now - 65 * 60 * 1000, "photos": [],
                   "gps": {"lat": 37.5665, "lng": 126.978, "acc": 9, "at": now, "source": "gps",
                           "placeName": "덕림빌딩 · 월산동"},
                   "freeMinutes": 120, "notified": False},
        "history": [
            {"id": "shot-h1", "floor": "B3", "pillar": "A-7", "tags": ["입구 근처"], "memo": "어제 점심때",
             "parkedAt": now - 26 * 60 * 60 * 1000, "leftAt": now - 24 * 60 * 60 * 1000, "photos": [],
             "gps": {"lat": 35.1466, "lng": 126.9012, "acc": 0, "at": now, "source": "map",
                     "placeName": "덕림빌딩 · 월산동", "address": "광주광역시 남구 덕림중앙길"},
             "freeMinutes": 60}]})
    await page.wait_for_timeout(400)
    await page.evaluate("() => document.getElementById('historyCard').scrollIntoView({block:'start'})")
    await page.wait_for_timeout(400)
    await page.screenshot(path=os.path.join(DOWNLOADS, "parking-spot-saver-v6-history-360.png"))
    record(os.path.exists(os.path.join(DOWNLOADS, "parking-spot-saver-v6-history-360.png")),
           "N9 기록 목록 스크린샷 저장")
    await page.locator('.history-item [data-act="nav"]').first.click()
    await page.wait_for_timeout(450)
    await page.screenshot(path=os.path.join(DOWNLOADS, "parking-spot-saver-v6-nav-modal-360.png"))
    record(os.path.exists(os.path.join(DOWNLOADS, "parking-spot-saver-v6-nav-modal-360.png")),
           "N9b 지도 안내 창 스크린샷 저장")
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(200)
    record(not errors, "N10 기록·지도 안내 사용 중 콘솔 오류 없음", errors[:4])
    await ctx.close()

    # ── N11: 서비스 워커 캐시 이름 pss-v7 ──
    ctx = await make_ctx(browser, viewport={"width": 360, "height": 740}, locale="ko-KR")
    page = await ctx.new_page()
    await page.goto(BASE + "/", wait_until="load")
    await page.wait_for_timeout(600)
    keys = await page.evaluate("""() => navigator.serviceWorker.ready
        .then(() => caches.keys()).catch(() => [])""")
    record(any(k == "pss-v7" for k in keys), "N11 서비스 워커 캐시 pss-v7", keys)
    await ctx.close()


async def main():
    photos = make_assets()
    httpd = serve()
    print("서버:", BASE, "| 루트:", ROOT)
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=LAUNCH_ARGS)
        print("\n[A] 기본 구조")
        ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, device_scale_factor=2,
                                        locale="ko-KR", permissions=["geolocation"], geolocation=GEO)
        ctx.set_default_timeout(12000)
        await suite_A(ctx)
        await ctx.close()

        print("\n[B] 기록 · 히어로")
        ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, device_scale_factor=2, locale="ko-KR")
        await suite_B(ctx)
        await ctx.close()

        print("\n[C] 사진 저장")
        ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, device_scale_factor=2, locale="ko-KR")
        await suite_C(ctx, photos)
        await ctx.close()

        print("\n[D] GPS · 지도")
        ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, device_scale_factor=2,
                                        locale="ko-KR", permissions=["geolocation"], geolocation=GEO)
        await suite_D(ctx)
        await ctx.close()

        print("\n[E] 무료주차 타이머")
        ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, device_scale_factor=2, locale="ko-KR")
        await suite_E(ctx)
        await ctx.close()

        print("\n[F] 공유")
        ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, device_scale_factor=2,
                                        locale="ko-KR", permissions=["geolocation"], geolocation=GEO)
        await suite_F(ctx)
        await ctx.close()

        print("\n[G] 출차 · 최근 기록")
        ctx = await make_ctx(browser, viewport={"width": 360, "height": 800}, device_scale_factor=2, locale="ko-KR")
        await suite_G(ctx)
        await ctx.close()

        print("\n[H] 레이아웃 320/360/412")
        await suite_H(browser)

        print("\n[I] 서비스 워커 · 오프라인")
        await suite_I(browser)

        print("\n[J] 스크린샷 · 콘솔 오류")
        await suite_J(browser)

        print("\n[K] 첫 화면 동선 360×740 · 사진만/GPS만 저장")
        await suite_K(browser, photos)

        print("\n[L] 버튼 확대 · 위→아래 세로 배치 (v1.2.0)")
        await suite_L(browser)

        print("\n[M] 위치 이름 · 지도에서 고르기 (v1.3.0)")
        await suite_M(browser)

        print("\n[N] 기록 동기화 · 눌러서 지도 안내 (v1.4.0)")
        await suite_N(browser)

        await browser.close()
    httpd.shutdown()

    passed = sum(1 for ok, _, _ in results if ok)
    failed = [(n, d) for ok, n, d in results if not ok]
    print("\n" + "=" * 62)
    print("결과: %d/%d 통과" % (passed, len(results)))
    if failed:
        print("실패:")
        for n, d in failed:
            print("  - %s :: %s" % (n, d))
    print("=" * 62)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
