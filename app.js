/* Parking Spot Saver · app.js
   주차 위치 기록 · 사진 · GPS · 무료주차 타이머 · 공유 · 최근 기록
   모든 데이터는 이 기기 안(localStorage + IndexedDB)에만 저장됩니다. */
(function () {
  'use strict';

  var STORE_KEY = 'pss.v1';
  var PHOTO_LS_KEY = 'pss.photos.v1';
  var MAX_PHOTOS = 2;
  var MAX_HISTORY = 20;
  var VERSION = 'v1.4.0';

  /* 위치 이름(역지오코딩) · 지도 고르기 */
  var NOMINATIM_URL = 'https://nominatim.openstreetmap.org/reverse';
  var TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  var FALLBACK_CENTER = { lat: 35.1466, lng: 126.9012 };   /* 광주 */

  var state = { active: null, history: [] };
  var editingId = null;          // 수정 중인 active id (null이면 새 기록)
  var draft = {
    floor: null,
    tags: [],
    files: [],                   // 새로 추가한 File들 (저장 시 압축)
    keepPhotoIds: [],            // 수정 시 유지할 기존 사진 id
    gps: null,
    freeMinutes: null
  };

  var el = {};
  var photoURLs = [];
  var tickHandle = null;
  var activePhotoIndex = 0;
  var placeToken = 0;            /* 늦게 온 위치 이름 응답을 버리기 위한 토큰 */
  var placeCache = {};           /* 'lat,lng' → {placeName, address} */
  var geocodeLastAt = 0;         /* Nominatim 1초 1회 제한 */
  var mapState = { map: null, marker: null, pick: null, resolved: null, token: 0, geoBusy: false };

  /* 빈 상태 배너 그림: 아이콘과 같은 차량 실루엣 */
  var BANNER_ART =
    '<svg viewBox="0 0 48 48" width="22" height="22" role="presentation" focusable="false">' +
      '<g transform="translate(1 1.4) scale(0.5)">' +
        '<path d="M8 44 L8 36 Q8 33 11 32 L30 30 L40 18 Q42 15 46 15 L74 15 Q78 15 80 18 L90 30 L109 32 Q112 33 112 36 L112 44 Q112 47 109 47 L11 47 Q8 47 8 44 Z" fill="#1B45D7"/>' +
        '<path d="M45 21 Q46 19 48 19 L72 19 Q74 19 75 21 L81 30 Q82 32 79 32 L42 32 Q39 32 40 30 Z" fill="#CFDAFA"/>' +
        '<circle cx="31" cy="45" r="8" fill="#1B45D7"/>' +
        '<circle cx="89" cy="45" r="8" fill="#1B45D7"/>' +
      '</g>' +
    '</svg>';


  /* ───────────────────────── 저장소 ───────────────────────── */
  function lsGet(key, fallback) {
    try {
      var raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (e) { return fallback; }
  }
  function lsSet(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); return true; }
    catch (e) { return false; }
  }

  function loadState() {
    var s = lsGet(STORE_KEY, null);
    if (s && typeof s === 'object') {
      state.active = s.active && typeof s.active === 'object' ? s.active : null;
      state.history = Array.isArray(s.history) ? s.history : [];
    } else {
      state.active = null;
      state.history = [];
    }
    if (state.active) {
      if (!Array.isArray(state.active.photos)) state.active.photos = [];
      if (!Array.isArray(state.active.tags)) state.active.tags = [];
    }
  }
  function persist() {
    var ok = lsSet(STORE_KEY, { active: state.active, history: state.history });
    if (!ok) toast('저장 공간이 부족해요. 사진을 지우고 다시 시도해 주세요.');
  }

  /* 사진 저장소: IndexedDB 우선, 실패하면 localStorage(data URL)로 대체 */
  var PhotoStore = {
    backend: 'pending',
    db: null,
    opening: null,

    init: function () {
      var self = this;
      if (self.opening) return self.opening;
      self.opening = new Promise(function (resolve) {
        var done = function (backend) { self.backend = backend; resolve(backend); };
        if (!('indexedDB' in window)) return done('ls');
        var req;
        try { req = indexedDB.open('pss-photos', 1); }
        catch (e) { return done('ls'); }
        var guard = setTimeout(function () { done('ls'); }, 2500);
        req.onupgradeneeded = function () {
          var db = req.result;
          if (!db.objectStoreNames.contains('photos')) db.createObjectStore('photos', { keyPath: 'id' });
        };
        req.onsuccess = function () {
          clearTimeout(guard);
          self.db = req.result;
          self.db.onversionchange = function () { try { self.db.close(); } catch (e) {} };
          done('idb');
        };
        req.onerror = function () { clearTimeout(guard); done('ls'); };
        req.onblocked = function () { clearTimeout(guard); done('ls'); };
      });
      return self.opening;
    },

    _idb: function (mode) {
      return this.db.transaction('photos', mode).objectStore('photos');
    },

    put: function (id, blob) {
      var self = this;
      return self.init().then(function () {
        if (self.backend === 'idb' && self.db) {
          return new Promise(function (resolve, reject) {
            var req = self._idb('readwrite').put({ id: id, blob: blob, type: blob.type, at: Date.now() });
            req.onsuccess = function () { resolve(id); };
            req.onerror = function () { reject(req.error || new Error('사진을 저장하지 못했어요')); };
          });
        }
        return blobToDataURL(blob).then(function (dataUrl) {
          var map = lsGet(PHOTO_LS_KEY, {});
          map[id] = dataUrl;
          var ok = lsSet(PHOTO_LS_KEY, map);
          if (!ok) throw new Error('저장 공간이 부족해 사진을 넣지 못했어요');
          return id;
        });
      });
    },

    get: function (id) {
      var self = this;
      return self.init().then(function () {
        if (self.backend === 'idb' && self.db) {
          return new Promise(function (resolve) {
            var req = self._idb('readonly').get(id);
            req.onsuccess = function () {
              var rec = req.result;
              if (!rec || !rec.blob) return resolve(null);
              resolve(URL.createObjectURL(rec.blob));
            };
            req.onerror = function () { resolve(null); };
          });
        }
        var map = lsGet(PHOTO_LS_KEY, {});
        return map[id] || null;
      });
    },

    del: function (id) {
      var self = this;
      return self.init().then(function () {
        if (self.backend === 'idb' && self.db) {
          return new Promise(function (resolve) {
            var req = self._idb('readwrite').delete(id);
            req.onsuccess = function () { resolve(); };
            req.onerror = function () { resolve(); };
          });
        }
        var map = lsGet(PHOTO_LS_KEY, {});
        if (map[id]) { delete map[id]; lsSet(PHOTO_LS_KEY, map); }
      });
    }
  };

  function blobToDataURL(blob) {
    return new Promise(function (resolve, reject) {
      var fr = new FileReader();
      fr.onload = function () { resolve(String(fr.result)); };
      fr.onerror = function () { reject(new Error('사진을 읽지 못했어요')); };
      fr.readAsDataURL(blob);
    });
  }

  /* ───────────────────────── 유틸 ───────────────────────── */
  function $(id) { return document.getElementById(id); }
  function uid() {
    return 'p' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  }
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function pad2(n) { return n < 10 ? '0' + n : String(n); }

  function fmtClock(ts) {
    var d = new Date(ts);
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function fmtWhen(ts) {
    if (!ts) return '';
    var d = new Date(ts), now = new Date();
    var midnight = function (x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); };
    var diffDays = Math.round((midnight(now) - midnight(d)) / 86400000);
    if (diffDays === 0) return '오늘 ' + fmtClock(ts);
    if (diffDays === 1) return '어제 ' + fmtClock(ts);
    var base = (d.getMonth() + 1) + '월 ' + d.getDate() + '일 ' + fmtClock(ts);
    if (d.getFullYear() !== now.getFullYear()) base = d.getFullYear() + '년 ' + base;
    return base;
  }
  function fmtElapsed(ms) {
    if (ms < 0) ms = 0;
    var mins = Math.floor(ms / 60000);
    if (mins < 1) return '방금 전';
    if (mins < 60) return mins + '분 전';
    var h = Math.floor(mins / 60), m = mins % 60;
    if (h < 24) return h + '시간' + (m ? ' ' + m + '분' : '') + ' 전';
    var d = Math.floor(h / 24);
    return d + '일 ' + (h % 24) + '시간 전';
  }
  /* 남은 시간: 10분 이하면 초 단위까지 */
  function fmtRemain(ms) {
    var sec = Math.floor(ms / 1000);
    var m = Math.floor(sec / 60), s = sec % 60;
    if (m >= 60) {
      var h = Math.floor(m / 60), mm = m % 60;
      return h + '시간' + (mm ? ' ' + mm + '분' : '') ;
    }
    if (ms <= 10 * 60 * 1000) return m + '분 ' + pad2(s) + '초';
    return m + '분';
  }
  function normPillar(v) {
    return String(v || '')
      .replace(/\s+/g, ' ')
      .trim()
      .toUpperCase()
      .slice(0, 16);
  }
  function fmtFreeLabel(min) {
    if (!min) return '설정 안 함';
    if (min < 60) return min + '분';
    var h = Math.floor(min / 60), m = min % 60;
    return h + '시간' + (m ? ' ' + m + '분' : '');
  }

  function toast(message, actionLabel, actionFn) {
    el.toastText.textContent = message;
    if (actionLabel && actionFn) {
      el.toastAction.hidden = false;
      el.toastAction.textContent = actionLabel;
      el.toastAction.onclick = function () {
        hideToast();
        actionFn();
      };
    } else {
      el.toastAction.hidden = true;
      el.toastAction.onclick = null;
    }
    el.toast.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(hideToast, actionLabel ? 5200 : 2600);
  }
  function hideToast() { el.toast.hidden = true; }

  /* ───────────────── 위치 이름 찾기 (역지오코딩) ───────────────── */
  function roundCoord(v) { return Math.round(Number(v) * 1e5) / 1e5; }

  /* 짧은 타임아웃이 있는 JSON 요청. 실패·지연은 null로 돌려준다. */
  function fetchJson(url, ms, init) {
    return new Promise(function (resolve, reject) {
      var ctrl = null;
      try { if (typeof AbortController !== 'undefined') ctrl = new AbortController(); } catch (e) { ctrl = null; }
      var done = false;
      var timer = setTimeout(function () {
        if (done) return;
        done = true;
        if (ctrl) { try { ctrl.abort(); } catch (e) {} }
        reject(new Error('시간 초과'));
      }, ms);
      var opts = init || {};
      if (ctrl) opts.signal = ctrl.signal;
      fetch(url, opts).then(function (res) {
        if (!res || !res.ok) throw new Error('응답 ' + (res ? res.status : '없음'));
        return res.json();
      }).then(function (data) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        resolve(data);
      }).catch(function (err) {
        if (done) return;
        done = true;
        clearTimeout(timer);
        reject(err);
      });
    });
  }

  function pickPart(obj, keys) {
    if (!obj) return '';
    for (var i = 0; i < keys.length; i++) {
      var v = obj[keys[i]];
      if (v && typeof v === 'string' && v.trim()) return v.trim();
    }
    return '';
  }

  var POI_KEYS = ['building', 'amenity', 'shop', 'tourism', 'office', 'leisure', 'historic',
                  'healthcare', 'school', 'university', 'retail', 'industrial', 'craft',
                  'club', 'man_made', 'public_transport', 'railway', 'aeroway', 'parking'];

  /* Nominatim 응답 → {poi, dong, road, placeName, address} */
  function parseNominatim(data) {
    var addr = (data && data.address) || {};
    var road = pickPart(addr, ['road', 'pedestrian', 'footway', 'cycleway', 'path', 'residential']);
    var dong = pickPart(addr, ['neighbourhood', 'suburb', 'quarter', 'village', 'town',
                               'city_district', 'borough', 'hamlet']);
    var poi = pickPart(data, ['name']) || pickPart(addr, POI_KEYS);
    if (poi && (poi === road || poi === dong)) poi = '';
    return {
      poi: poi,
      dong: dong,
      road: road,
      placeName: buildPlaceLabel(poi, dong, road, ''),
      address: buildAddressText(addr, data && data.display_name)
    };
  }

  /* '건물/장소명 · 동네' 또는 '동네 · 도로명' */
  function buildPlaceLabel(poi, dong, road, fallback) {
    if (poi && dong && poi !== dong) return poi + ' · ' + dong;
    if (poi) return poi;
    if (dong && road && dong !== road) return dong + ' · ' + road;
    if (dong) return dong;
    if (road) return road;
    return fallback || '';
  }

  function buildAddressText(addr, displayName) {
    var parts = [];
    var province = pickPart(addr, ['province', 'state', 'region']);
    var city = pickPart(addr, ['city', 'town', 'municipality']);
    /* '전남광주통합특별시' + '광주'처럼 겹치면 짧은 쪽을 버린다 */
    if (province && city && (province.indexOf(city) >= 0 || city.indexOf(province) >= 0)) city = '';
    [province, city,
     pickPart(addr, ['city_district', 'borough', 'county', 'district']),
     pickPart(addr, ['road', 'pedestrian', 'footway', 'residential'])
    ].forEach(function (p) {
      if (p && parts.indexOf(p) < 0) parts.push(p);
    });
    var line = parts.join(' ');
    var num = pickPart(addr, ['house_number']);
    if (num) line = (line ? line + ' ' : '') + num;
    if (!line && displayName) line = String(displayName).split(',').slice(0, 3).join(' ').trim();
    return line.slice(0, 90);
  }

  /* 좌표 → {placeName, address} (실패하면 null). Nominatim 예절상 1초에 한 번만 부른다. */
  function resolvePlace(lat, lng) {
    var key = roundCoord(lat) + ',' + roundCoord(lng);
    if (placeCache[key]) return Promise.resolve(placeCache[key]);
    var wait = Math.max(0, 1100 - (Date.now() - geocodeLastAt));
    return new Promise(function (resolve) { setTimeout(resolve, wait); }).then(function () {
      geocodeLastAt = Date.now();
      var url = NOMINATIM_URL + '?format=jsonv2&lat=' + lat + '&lon=' + lng +
                '&zoom=18&addressdetails=1&accept-language=ko';
      return fetchJson(url, 7000);
    }).then(function (data) {
      var base = parseNominatim(data);
      return base;
    }).then(function (result) {
      if (result && result.placeName) placeCache[key] = result;
      return result && result.placeName ? result : null;
    }).catch(function () { return null; });
  }

  function accuracyText(gps) {
    if (!gps) return '';
    if (gps.acc > 0) return '정확도 ±' + gps.acc + 'm';
    return gps.source === 'map' ? '지도에서 고른 위치' : '정확도 확인 안 됨';
  }

  /* GPS/지도로 담은 좌표에 이름을 붙이고 화면에 보여 준다 */
  function lookupAndApplyPlace(gps) {
    if (!gps) return;
    var token = ++placeToken;
    resolvePlace(gps.lat, gps.lng).then(function (result) {
      if (draft.gps === gps && token === placeToken) {
        if (result && !gps.placeEdited) {
          gps.placeName = result.placeName;
          gps.address = result.address || '';
        }
        renderPlaceBox();
        setGpsStatus(result && result.placeName
          ? '✓ ' + result.placeName + ' · ' + accuracyText(gps)
          : '✓ GPS 저장됨 · ' + accuracyText(gps) + ' · 위치 이름은 못 찾았어요', 'ok');
        return;
      }
      if (!result || gps.placeEdited) return;
      /* 이름을 찾는 사이에 저장이 끝났어도, 같은 좌표의 기록에는 이름을 붙여 준다 */
      var active = state.active;
      if (active && active.gps && !active.gps.placeName &&
          Math.abs(active.gps.lat - gps.lat) < 1e-6 && Math.abs(active.gps.lng - gps.lng) < 1e-6) {
        active.gps.placeName = result.placeName;
        active.gps.address = result.address || '';
        persist();
        renderHero();
        renderHistory();
      }
    });
  }

  function renderPlaceBox() {
    var gps = draft.gps;
    if (!gps || (!gps.placeName && !gps.address)) {
      el.placeBox.hidden = true;
      el.placeNameInput.hidden = true;
      return;
    }
    el.placeBox.hidden = false;
    el.placeName.textContent = gps.placeName || '위치 이름 없음';
    el.placeAddr.textContent = (gps.address || '') +
      (gps.address ? ' · ' : '') + accuracyText(gps);
    if (el.placeNameInput.hidden) el.placeNameInput.value = gps.placeName || '';
  }

  function togglePlaceEdit() {
    if (!draft.gps) return;
    if (el.placeNameInput.hidden) {
      el.placeNameInput.hidden = false;
      el.placeNameInput.value = draft.gps.placeName || '';
      el.placeNameInput.focus();
    } else {
      el.placeNameInput.hidden = true;
      el.btnPlaceEdit.focus();
    }
  }

  function onPlaceNameInput() {
    if (!draft.gps) return;
    var v = String(el.placeNameInput.value || '').replace(/\s+/g, ' ').trim().slice(0, 40);
    draft.gps.placeName = v;
    draft.gps.placeEdited = true;
    el.placeName.textContent = v || '위치 이름 없음';
  }

  /* ───────────────────────── 초기화 ───────────────────────── */
  function init() {
    el.hero = $('hero');
    el.formCard = $('formCard');
    el.formTitle = $('formTitle');
    el.formClose = $('formClose');
    el.floorChips = $('floorChips');
    el.floorCustom = $('floorCustom');
    el.pillarInput = $('pillarInput');
    el.tagChips = $('tagChips');
    el.memoInput = $('memoInput');
    el.photoList = $('photoList');
    el.btnCamera = $('btnCamera');
    el.btnGallery = $('btnGallery');
    el.cameraInput = $('cameraInput');
    el.galleryInput = $('galleryInput');
    el.photoHint = $('photoHint');
    el.gpsStatus = $('gpsStatus');
    el.btnGps = $('btnGps');
    el.gpsLabel = $('gpsLabel');
    el.btnMapPick = $('btnMapPick');
    el.placeBox = $('placeBox');
    el.placeName = $('placeName');
    el.placeAddr = $('placeAddr');
    el.btnPlaceEdit = $('btnPlaceEdit');
    el.placeNameInput = $('placeNameInput');
    el.mapModal = $('mapModal');
    el.mapCanvas = $('mapCanvas');
    el.mapPlace = $('mapPlace');
    el.mapAddr = $('mapAddr');
    el.btnMapClose = $('btnMapClose');
    el.btnMapLocate = $('btnMapLocate');
    el.btnMapApply = $('btnMapApply');
    el.navModal = $('navModal');
    el.navSheet = $('navSheet');
    el.navSpot = $('navSpot');
    el.navSpotMeta = $('navSpotMeta');
    el.navKakao = $('navKakao');
    el.navNaver = $('navNaver');
    el.navGoogle = $('navGoogle');
    el.btnNavClose = $('btnNavClose');
    el.timerChips = $('timerChips');
    el.timerCustom = $('timerCustom');
    el.formError = $('formError');
    el.btnSave = $('btnSave');
    el.btnCancel = $('btnCancel');
    el.historyList = $('historyList');
    el.historyEmpty = $('historyEmpty');
    el.historyCount = $('historyCount');
    el.modal = $('modal');
    el.modalImg = $('modalImg');
    el.toast = $('toast');
    el.toastText = $('toastText');
    el.toastAction = $('toastAction');
    $('versionLabel').textContent = VERSION;

    PhotoStore.init();

    /* 층 칩 */
    el.floorChips.addEventListener('click', function (e) {
      var btn = e.target.closest('.chip');
      if (!btn) return;
      var val = btn.getAttribute('data-floor');
      if (val === '__custom') {
        setFloor('__custom');
        el.floorCustom.hidden = false;
        el.floorCustom.focus();
      } else {
        el.floorCustom.hidden = true;
        el.floorCustom.value = '';
        setFloor(val);
      }
    });
    el.floorCustom.addEventListener('input', function () {
      if (draft.floor === '__custom') syncFloorChips();
    });

    /* 태그 칩 */
    el.tagChips.addEventListener('click', function (e) {
      var btn = e.target.closest('.chip');
      if (!btn) return;
      var tag = btn.getAttribute('data-tag');
      var i = draft.tags.indexOf(tag);
      if (i >= 0) draft.tags.splice(i, 1);
      else draft.tags.push(tag);
      syncTagChips();
    });

    /* 사진 */
    el.btnCamera.addEventListener('click', function () { el.cameraInput.click(); });
    el.btnGallery.addEventListener('click', function () { el.galleryInput.click(); });
    el.cameraInput.addEventListener('change', function () { onFilesPicked(el.cameraInput); });
    el.galleryInput.addEventListener('change', function () { onFilesPicked(el.galleryInput); });

    /* GPS · 지도 */
    el.btnGps.addEventListener('click', grabGps);
    el.btnMapPick.addEventListener('click', openMapPick);
    el.btnPlaceEdit.addEventListener('click', togglePlaceEdit);
    el.placeNameInput.addEventListener('input', onPlaceNameInput);
    el.placeNameInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); el.placeNameInput.blur(); }
    });
    el.placeNameInput.addEventListener('blur', function () { el.placeNameInput.hidden = true; });
    el.btnMapClose.addEventListener('click', closeMapPick);
    $('mapBackdrop').addEventListener('click', closeMapPick);
    el.btnMapLocate.addEventListener('click', function () { locateForMap(false); });
    el.btnMapApply.addEventListener('click', applyMapPick);

    /* 기록 → 지도 고르기 */
    el.btnNavClose.addEventListener('click', closeNavChoice);
    $('navBackdrop').addEventListener('click', closeNavChoice);
    [el.navKakao, el.navNaver, el.navGoogle].forEach(function (a) {
      a.addEventListener('click', closeNavChoice);
    });

    /* 타이머 칩 */
    el.timerChips.addEventListener('click', function (e) {
      var btn = e.target.closest('.chip');
      if (!btn) return;
      var raw = btn.getAttribute('data-min');
      if (raw === '__custom') {
        draft.freeMinutes = -1;
        el.timerCustom.hidden = false;
        el.timerCustom.focus();
        syncTimerChips();
      } else {
        el.timerCustom.hidden = true;
        el.timerCustom.value = '';
        draft.freeMinutes = Number(raw) > 0 ? Number(raw) : null;
        syncTimerChips();
      }
    });
    el.timerCustom.addEventListener('input', function () {
      var v = parseInt(el.timerCustom.value, 10);
      draft.freeMinutes = isFinite(v) && v > 0 ? Math.min(v, 1440) : null;
      syncTimerChips();
    });

    el.btnSave.addEventListener('click', saveSpot);
    el.btnCancel.addEventListener('click', function () { exitEditMode(); resetForm(); render(); });
    el.formClose.addEventListener('click', function () { exitEditMode(); resetForm(); render(); });
    el.pillarInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); saveSpot(); }
    });

    $('modalBackdrop').addEventListener('click', closeModal);
    $('btnModalClose').addEventListener('click', closeModal);
    $('btnPhotoDelete').addEventListener('click', deleteActivePhoto);
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      if (!el.mapModal.hidden) { closeMapPick(); return; }
      if (!el.navModal.hidden) { closeNavChoice(); return; }
      closeModal();
    });

    loadState();
    resetForm();
    render();
    startTick();
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) tick();
    });
    registerServiceWorker();
  }

  function registerServiceWorker() {
    if (!('serviceWorker' in navigator) || location.protocol === 'file:') return;
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('./sw.js').catch(function () { /* 오프라인 캐시는 없어도 동작 */ });
    });
  }

  /* ───────────────────────── 폼 상태 ───────────────────────── */
  function setFloor(val) {
    draft.floor = val;
    syncFloorChips();
    clearError();
  }
  function syncFloorChips() {
    var custom = draft.floor === '__custom';
    Array.prototype.forEach.call(el.floorChips.querySelectorAll('.chip'), function (btn) {
      var v = btn.getAttribute('data-floor');
      var on = custom ? v === '__custom'
        : (v === draft.floor || (v === '__custom' && !!draft.floor && isCustomFloor(draft.floor)));
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  function isCustomFloor(v) {
    return ['지상', 'B1', 'B2', 'B3', 'B4', 'B5'].indexOf(v) < 0;
  }
  function syncTagChips() {
    Array.prototype.forEach.call(el.tagChips.querySelectorAll('.chip'), function (btn) {
      var on = draft.tags.indexOf(btn.getAttribute('data-tag')) >= 0;
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  function syncTimerChips() {
    var fm = draft.freeMinutes;
    var custom = fm === -1 || (fm != null && [30, 60, 120, 180].indexOf(fm) < 0);
    Array.prototype.forEach.call(el.timerChips.querySelectorAll('.chip'), function (btn) {
      var raw = btn.getAttribute('data-min');
      var on;
      if (raw === '__custom') on = custom;
      else if (Number(raw) === 0) on = (fm == null);
      else on = !custom && Number(raw) === fm;
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  function currentFloor() {
    if (draft.floor === '__custom') return String(el.floorCustom.value || '').replace(/\s+/g, ' ').trim().slice(0, 14);
    return draft.floor || '';
  }
  function currentFreeMinutes() {
    if (draft.freeMinutes === -1) {
      var v = parseInt(el.timerCustom.value, 10);
      return isFinite(v) && v > 0 ? Math.min(v, 1440) : null;
    }
    return draft.freeMinutes || null;
  }
  function showError(msg) {
    el.formError.textContent = msg;
    el.formError.hidden = false;
  }
  function clearError() { el.formError.hidden = true; }

  function resetForm() {
    placeToken++;
    draft = { floor: null, tags: [], files: [], keepPhotoIds: [], gps: null, freeMinutes: null };
    el.pillarInput.value = '';
    el.memoInput.value = '';
    el.floorCustom.value = '';
    el.floorCustom.hidden = true;
    el.timerCustom.value = '';
    el.timerCustom.hidden = true;
    el.cameraInput.value = '';
    el.galleryInput.value = '';
    el.placeNameInput.value = '';
    el.placeNameInput.hidden = true;
    el.placeBox.hidden = true;
    el.gpsStatus.textContent = '기둥 번호나 출구 사진을 최대 2장까지 담을 수 있어요. 안 찍어도 저장돼요.';
    el.gpsStatus.className = 'gps-status';
    el.btnGps.disabled = false;
    el.gpsLabel.textContent = 'GPS 위치 잡기';
    syncFloorChips();
    syncTagChips();
    syncTimerChips();
    clearError();
    renderFormPhotos();
  }

  function renderFormPhotos() {
    el.photoList.innerHTML = '';
    var count = draft.keepPhotoIds.length + draft.files.length;
    draft.keepPhotoIds.forEach(function (id, idx) {
      var wrap = document.createElement('div');
      wrap.className = 'photo-thumb';
      wrap.setAttribute('data-photo-id', id);
      wrap.innerHTML = '<img alt="저장된 사진 ' + (idx + 1) + '"><span class="photo-badge">저장됨</span>';
      el.photoList.appendChild(wrap);
      PhotoStore.get(id).then(function (url) {
        if (!url) return;
        var img = wrap.querySelector('img');
        if (img) { img.src = url; }
      });
    });
    draft.files.forEach(function (file, idx) {
      var url = URL.createObjectURL(file);
      photoURLs.push(url);
      var wrap = document.createElement('div');
      wrap.className = 'photo-thumb';
      wrap.innerHTML = '<img alt="새 사진 ' + (idx + 1) + '"><span class="photo-badge">새 사진</span>';
      wrap.querySelector('img').src = url;
      el.photoList.appendChild(wrap);
    });
    var full = count >= MAX_PHOTOS;
    el.btnCamera.disabled = full;
    el.btnGallery.disabled = full;
    el.photoHint.hidden = !full;
    el.photoHint.textContent = full
      ? '사진은 ' + MAX_PHOTOS + '장까지예요. 바꾸려면 사진을 지우고 다시 넣어 주세요.'
      : '';
  }

  function revokePhotoURLs() {
    photoURLs.forEach(function (u) { try { URL.revokeObjectURL(u); } catch (e) {} });
    photoURLs = [];
  }

  function onFilesPicked(input) {
    var files = Array.prototype.slice.call(input.files || []);
    input.value = '';
    if (!files.length) return;
    var room = MAX_PHOTOS - (draft.keepPhotoIds.length + draft.files.length);
    if (room <= 0) { toast('사진은 ' + MAX_PHOTOS + '장까지 저장할 수 있어요.'); return; }
    var accepted = 0;
    for (var i = 0; i < files.length && accepted < room; i++) {
      var f = files[i];
      if (!/^image\//.test(f.type)) continue;
      draft.files.push(f);
      accepted++;
    }
    if (!accepted) { toast('사진 파일만 넣을 수 있어요.'); return; }
    if (files.length > accepted) toast('사진은 ' + MAX_PHOTOS + '장까지예요.');
    clearError();
    renderFormPhotos();
  }

  /* ───────────────────────── GPS ───────────────────────── */
  function grabGps() {
    if (!navigator.geolocation) {
      setGpsStatus('이 브라우저에서는 GPS를 쓸 수 없어요.', 'err');
      return;
    }
    el.btnGps.disabled = true;
    el.gpsLabel.textContent = '찾는 중…';
    setGpsStatus('GPS 신호를 잡고 있어요. 잠시만 기다려 주세요.', '');
    var done = false;
    var finish = function () {
      if (done) return;
      done = true;
      el.btnGps.disabled = false;
      el.gpsLabel.textContent = 'GPS 위치 잡기';
    };
    var timer = setTimeout(function () {
      finish();
      setGpsStatus('시간이 너무 오래 걸려요. 야외에서 다시 시도해 주세요.', 'err');
    }, 14000);

    navigator.geolocation.getCurrentPosition(function (pos) {
      clearTimeout(timer); finish();
      var c = pos.coords;
      draft.gps = {
        lat: Math.round(c.latitude * 1e6) / 1e6,
        lng: Math.round(c.longitude * 1e6) / 1e6,
        acc: Math.round(c.accuracy || 0),
        at: Date.now(),
        source: 'gps'
      };
      setGpsStatus('✓ GPS 저장됨 · ' + accuracyText(draft.gps) + ' · 위치 이름 찾는 중…', 'ok');
      renderPlaceBox();
      lookupAndApplyPlace(draft.gps);
    }, function (err) {
      clearTimeout(timer); finish();
      var msg = '위치를 가져오지 못했어요. ';
      if (err && err.code === 1) msg += '브라우저 설정에서 위치 권한을 허용해 주세요.';
      else if (err && err.code === 3) msg += '신호가 약해요. 하늘이 보이는 곳에서 다시 시도해 주세요.';
      else msg += '잠시 후 다시 시도해 주세요.';
      setGpsStatus(msg, 'err');
    }, { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 });
  }

  function setGpsStatus(text, cls) {
    el.gpsStatus.textContent = text;
    el.gpsStatus.className = 'gps-status' + (cls ? ' ' + cls : '');
  }

  /* ───────────────── 지도에서 위치 고르기 (Leaflet) ───────────────── */
  function pinIcon() {
    return L.divIcon({
      className: 'pss-pin',
      html: '<span class="pss-pin-dot"></span>',
      iconSize: [26, 26],
      iconAnchor: [13, 13]
    });
  }

  function openMapPick() {
    if (!window.L) {
      toast('지도를 불러오지 못했어요. GPS 위치 잡기를 써 주세요.');
      return;
    }
    var start = draft.gps;
    var center = start
      ? [start.lat, start.lng]
      : [FALLBACK_CENTER.lat, FALLBACK_CENTER.lng];
    el.mapModal.hidden = false;
    document.body.classList.add('map-open');
    ensureMap(center);
    if (start && start.lat != null) setMapPick(start.lat, start.lng, false);
    else locateForMap(true);
  }

  function closeMapPick() {
    el.mapModal.hidden = true;
    document.body.classList.remove('map-open');
    mapState.token++;
    mapState.resolved = null;
  }

  function ensureMap(center) {
    if (!mapState.map) {
      mapState.map = L.map('mapCanvas', { zoomControl: true, attributionControl: true })
        .setView(center, 17);
      L.tileLayer(TILE_URL, {
        maxZoom: 19,
        minZoom: 11,
        attribution: '지도 © OpenStreetMap'
      }).addTo(mapState.map);
      mapState.marker = L.marker(center, { draggable: true, icon: pinIcon() }).addTo(mapState.map);
      mapState.map.on('click', function (e) {
        setMapPick(e.latlng.lat, e.latlng.lng, true);
      });
      mapState.marker.on('dragend', function () {
        var p = mapState.marker.getLatLng();
        setMapPick(p.lat, p.lng, false);
      });
    } else {
      mapState.map.setView(center, mapState.map.getZoom() || 17);
      if (mapState.marker) mapState.marker.setLatLng(center);
    }
    setTimeout(function () {
      if (mapState.map) mapState.map.invalidateSize();
    }, 80);
  }

  function locateForMap(initial) {
    if (!navigator.geolocation) {
      if (!initial) toast('이 브라우저에서는 GPS를 쓸 수 없어요.');
      return;
    }
    if (mapState.geoBusy) return;
    mapState.geoBusy = true;
    el.btnMapLocate.disabled = true;
    el.btnMapLocate.textContent = '찾는 중…';
    var done = function () {
      mapState.geoBusy = false;
      el.btnMapLocate.disabled = false;
      el.btnMapLocate.textContent = '현재 위치로';
    };
    navigator.geolocation.getCurrentPosition(function (pos) {
      done();
      if (!mapState.map) return;
      var c = pos.coords;
      mapState.map.setView([c.latitude, c.longitude], 18);
      setMapPick(c.latitude, c.longitude, false);
      if (!initial) toast('현재 위치로 이동했어요');
    }, function () {
      done();
      if (!initial) toast('현재 위치를 가져오지 못했어요. 지도를 직접 눌러 주세요.');
      else if (!mapState.pick) setMapPick(FALLBACK_CENTER.lat, FALLBACK_CENTER.lng, false);
    }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 });
  }

  function setMapPick(lat, lng, panTo) {
    var flat = Math.round(Number(lat) * 1e6) / 1e6;
    var flng = Math.round(Number(lng) * 1e6) / 1e6;
    mapState.pick = { lat: flat, lng: flng };
    if (panTo) {
      if (mapState.marker) mapState.marker.setLatLng([flat, flng]);
      if (mapState.map) mapState.map.panTo([flat, flng], { animate: true });
    }
    mapState.resolved = null;
    el.mapPlace.textContent = '위치 이름 찾는 중…';
    el.mapAddr.textContent = '좌표 ' + flat.toFixed(5) + ', ' + flng.toFixed(5);
    var token = ++mapState.token;
    clearTimeout(mapState._t);
    mapState._t = setTimeout(function () {
      resolvePlace(flat, flng).then(function (result) {
        if (token !== mapState.token) return;
        if (!result || !result.placeName) {
          mapState.resolved = null;
          el.mapPlace.textContent = '위치 이름을 못 찾았어요';
          el.mapAddr.textContent = '좌표 ' + flat.toFixed(5) + ', ' + flng.toFixed(5) + ' 로 저장할 수 있어요';
          return;
        }
        mapState.resolved = result;
        el.mapPlace.textContent = '📍 ' + result.placeName;
        el.mapAddr.textContent = (result.address ? result.address + ' · ' : '') +
          '좌표 ' + flat.toFixed(5) + ', ' + flng.toFixed(5);
      });
    }, 300);
  }

  function applyMapPick() {
    var p = mapState.pick;
    if (!p) { toast('지도에서 주차한 자리를 먼저 눌러 주세요.'); return; }
    var resolved = mapState.resolved;
    var prev = draft.gps;
    var same = prev && Math.abs(prev.lat - p.lat) < 1e-5 && Math.abs(prev.lng - p.lng) < 1e-5;
    draft.gps = {
      lat: p.lat,
      lng: p.lng,
      acc: same && prev.acc ? prev.acc : 0,
      at: Date.now(),
      source: 'map',
      placeName: resolved ? resolved.placeName : (prev ? prev.placeName || '' : ''),
      address: resolved ? (resolved.address || '') : (prev ? prev.address || '' : '')
    };
    placeToken++;   /* GPS 버튼으로 걸어 둔 늦은 응답은 버린다 */
    closeMapPick();
    renderPlaceBox();
    setGpsStatus('✓ 지도에서 위치를 정했어요 · ' + accuracyText(draft.gps), 'ok');
    if (!resolved) lookupAndApplyPlace(draft.gps);
    toast('지도에서 고른 위치를 담았어요');
    var saveBtn = el.btnSave;
    if (saveBtn && !el.formCard.hidden) saveBtn.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  /* ───────────────────────── 저장 / 수정 ───────────────────────── */
  function saveSpot() {
    clearError();
    var floor = currentFloor();
    var pillar = normPillar(el.pillarInput.value);
    var photoCount = draft.keepPhotoIds.length + draft.files.length;
    var hasGps = !!draft.gps;
    /* 사진만, GPS만, 층만 — 무엇이든 하나 담았으면 바로 저장된다.
       (기둥 번호를 몰라도 막지 않는다: 주차 직후 3초 안에 저장하는 게 목적) */
    if (!floor && !pillar && !photoCount && !hasGps) {
      showError('층을 고르거나 사진·GPS를 먼저 담아 주세요. 그 중 하나만 있어도 저장돼요.');
      return;
    }
    if (draft.freeMinutes === -1 && !currentFreeMinutes()) {
      showError('무료주차 시간을 분 단위로 적어 주세요. (예: 90)');
      el.timerCustom.focus();
      return;
    }

    var memo = String(el.memoInput.value || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    var freeMinutes = currentFreeMinutes();
    var newFiles = draft.files.slice();
    var keep = draft.keepPhotoIds.slice();
    var saveBtn = el.btnSave;
    saveBtn.disabled = true;
    saveBtn.textContent = newFiles.length ? '사진 저장하는 중…' : '저장하는 중…';

    var jobs = newFiles.map(function (file) {
      return compressImage(file).then(function (out) {
        var id = uid();
        return PhotoStore.put(id, out.blob).then(function () { return id; });
      }).catch(function () { return null; });
    });

    Promise.all(jobs).then(function (ids) {
      var added = ids.filter(Boolean);
      var photos = keep.concat(added).slice(0, MAX_PHOTOS);
      var photoFailed = added.length < newFiles.length;
      finishSave(photos);
      if (photoFailed) toast('사진 일부를 저장하지 못했어요. 기록은 저장됐어요.');
      return photos;
    }).catch(function () {
      finishSave(keep);
    });

    function finishSave(photos) {
      var now = Date.now();
      if (editingId) {
        var target = state.active;
        if (target && target.id === editingId) {
          target.floor = floor;
          target.pillar = pillar;
          target.tags = draft.tags.slice();
          target.memo = memo;
          target.photos = photos;
          target.gps = draft.gps || null;
          target.freeMinutes = freeMinutes;
          target.notified = false;
        }
        editingId = null;
      } else {
        if (state.active) {
          state.active.leftAt = now;
          pushHistory(state.active);
        }
        state.active = {
          id: uid(),
          floor: floor,
          pillar: pillar,
          tags: draft.tags.slice(),
          memo: memo,
          parkedAt: now,
          photos: photos,
          gps: draft.gps || null,
          freeMinutes: freeMinutes,
          notified: false
        };
      }
      persist();
      saveBtn.disabled = false;
      saveBtn.textContent = '내 차 위치 저장';
      resetForm();
      render();
      window.scrollTo({ top: 0, behavior: 'smooth' });
      toast('내 차 위치를 저장했어요');
    }
  }

  function pushHistory(spot) {
    state.history.unshift({
      id: spot.id,
      floor: spot.floor,
      pillar: spot.pillar,
      tags: (spot.tags || []).slice(),
      memo: spot.memo || '',
      parkedAt: spot.parkedAt,
      leftAt: spot.leftAt || Date.now(),
      photos: (spot.photos || []).slice(),
      gps: spot.gps || null,
      freeMinutes: spot.freeMinutes || null
    });
    if (state.history.length > MAX_HISTORY) {
      var dropped = state.history.splice(MAX_HISTORY);
      dropped.forEach(cleanupPhotos);
    }
  }

  function cleanupPhotos(entry) {
    (entry.photos || []).forEach(function (id) { PhotoStore.del(id); });
  }

  function exitEditMode() {
    editingId = null;
    el.formTitle.textContent = '주차 자리 기록';
    el.btnSave.textContent = '내 차 위치 저장';
    el.formClose.hidden = true;
    el.btnCancel.hidden = true;
  }

  function startEdit() {
    if (!state.active) return;
    var s = state.active;
    editingId = s.id;
    draft = {
      floor: s.floor,
      tags: (s.tags || []).slice(),
      files: [],
      keepPhotoIds: (s.photos || []).slice(0, MAX_PHOTOS),
      gps: s.gps || null,
      freeMinutes: s.freeMinutes || null
    };
    el.pillarInput.value = s.pillar || '';
    el.memoInput.value = s.memo || '';
    if (s.floor && isCustomFloor(s.floor)) {
      draft.floor = '__custom';
      el.floorCustom.hidden = false;
      el.floorCustom.value = s.floor || '';
    } else {
      el.floorCustom.hidden = true;
      el.floorCustom.value = '';
    }
    if (s.freeMinutes && [30, 60, 120, 180].indexOf(s.freeMinutes) < 0) {
      el.timerCustom.hidden = false;
      el.timerCustom.value = String(s.freeMinutes);
    } else {
      el.timerCustom.hidden = true;
      el.timerCustom.value = '';
    }
    if (s.gps) {
      setGpsStatus('✓ GPS 저장됨 · ' + accuracyText(s.gps), 'ok');
      renderPlaceBox();
    } else {
      setGpsStatus('아직 저장된 위치가 없어요.', '');
      el.placeBox.hidden = true;
    }
    el.formCard.hidden = false;
    el.formTitle.textContent = '주차 자리 수정';
    el.btnSave.textContent = '수정 완료';
    el.formClose.hidden = false;
    el.btnCancel.hidden = false;
    el.placeNameInput.hidden = true;
    syncFloorChips(); syncTagChips(); syncTimerChips();
    renderFormPhotos();
    el.formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
    clearError();
  }

  /* ───────────────────────── 이미지 압축 ───────────────────────── */
  function compressImage(file, maxSide, quality) {
    maxSide = maxSide || 1280;
    quality = quality || 0.72;
    return new Promise(function (resolve, reject) {
      if (!/^image\//.test(file.type)) return reject(new Error('이미지가 아니에요'));
      var url = URL.createObjectURL(file);
      var img = new Image();
      img.onload = function () {
        try {
          var w = img.naturalWidth || img.width;
          var h = img.naturalHeight || img.height;
          if (!w || !h) throw new Error('사진 크기를 알 수 없어요');
          var scale = Math.min(1, maxSide / Math.max(w, h));
          var tw = Math.max(1, Math.round(w * scale));
          var th = Math.max(1, Math.round(h * scale));
          var canvas = document.createElement('canvas');
          canvas.width = tw; canvas.height = th;
          var ctx = canvas.getContext('2d');
          ctx.fillStyle = '#ffffff';
          ctx.fillRect(0, 0, tw, th);
          ctx.drawImage(img, 0, 0, tw, th);
          var finish = function (blob) {
            URL.revokeObjectURL(url);
            if (!blob) return reject(new Error('사진을 변환하지 못했어요'));
            resolve({ blob: blob, w: tw, h: th });
          };
          if (canvas.toBlob) canvas.toBlob(finish, 'image/jpeg', quality);
          else {
            var dataUrl = canvas.toDataURL('image/jpeg', quality);
            var bin = atob(dataUrl.split(',')[1]);
            var arr = new Uint8Array(bin.length);
            for (var i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
            finish(new Blob([arr], { type: 'image/jpeg' }));
          }
        } catch (e) {
          URL.revokeObjectURL(url);
          reject(e);
        }
      };
      img.onerror = function () {
        URL.revokeObjectURL(url);
        reject(new Error('사진을 읽지 못했어요'));
      };
      img.src = url;
    });
  }

  /* ───────────────────────── 렌더: 히어로 ───────────────────────── */
  function render() {
    revokePhotoURLs();
    renderHero();
    renderHistory();
    renderFormPhotosVisibility();
  }

  function renderFormPhotosVisibility() {
    // 폼은 항상 보이되, 저장된 위치가 있으면 접어 둔다 (1~2탭 흐름)
    if (state.active && !editingId) {
      el.formCard.hidden = true;
    } else {
      el.formCard.hidden = false;
    }
  }

  /* 히어로 큰 글씨: 층·기둥 중 있는 것만, 둘 다 없으면 사진·GPS로 저장된 자리임을 보여 준다 */
  function heroPlaceHtml(s) {
    var floor = s.floor ? String(s.floor) : '';
    var pillar = s.pillar ? String(s.pillar) : '';
    if (floor && pillar) {
      return '<div class="hero-place">' +
        '<span class="hero-floor" id="heroFloor">' + esc(floor) + '</span>' +
        '<span class="hero-sep" aria-hidden="true">·</span>' +
        '<span class="hero-pillar" id="heroPillar">' + esc(pillar) + '</span>' +
      '</div>';
    }
    if (pillar) {
      return '<div class="hero-place"><span class="hero-pillar" id="heroPillar">' + esc(pillar) + '</span></div>';
    }
    if (floor) {
      return '<div class="hero-place"><span class="hero-floor" id="heroFloor">' + esc(floor) + '</span></div>';
    }
    var photos = (s.photos || []).length;
    var label = s.gps && photos ? '사진·GPS로 저장'
      : s.gps ? 'GPS로 저장'
      : photos ? '사진으로 저장' : '위치 저장됨';
    return '<div class="hero-place"><span class="hero-floor hero-floor-solo" id="heroFloor">' + esc(label) + '</span></div>';
  }

  function renderHero() {
    var s = state.active;
    if (!s) {
      el.hero.className = 'hero is-empty';
      el.hero.innerHTML =
        '<span class="banner-badge" aria-hidden="true">' + BANNER_ART + '</span>' +
        '<div class="banner-text">' +
          '<p class="banner-title">아직 저장한 위치가 없어요</p>' +
          '<p class="banner-sub">사진·GPS·층 하나만 담고 저장하세요</p>' +
        '</div>';
      el.formCard.hidden = false;
      return;
    }
    el.hero.className = 'hero is-active';
    var tagsHtml = (s.tags || []).map(function (t) {
      return '<span class="hero-tag">' + esc(t) + '</span>';
    }).join('');
    var memoHtml = s.memo ? '<p class="hero-memo">' + esc(s.memo) + '</p>' : '';
    var photosHtml = (s.photos || []).length
      ? '<div class="hero-photos" id="heroPhotos"></div>' : '';

    var placeHtml = heroPlaceHtml(s);
    var timerHtml = '';
    if (s.freeMinutes) {
      timerHtml =
        '<div class="timer" id="timerBox">' +
          '<p class="timer-label"><span>무료주차 ' + esc(fmtFreeLabel(s.freeMinutes)) + '</span><span id="timerState"></span></p>' +
          '<div class="timer-value" id="timerValue">–</div>' +
          '<div class="timer-bar"><i id="timerFill"></i></div>' +
          '<p class="timer-note" id="timerNote"></p>' +
          (('Notification' in window) ? '<button type="button" class="btn-notify" id="btnNotify" hidden>무료시간 다 되면 알림 받기</button>' : '') +
        '</div>';
    }

    var mapHtml = s.gps ? mapRowHtml(s.gps) :
      '<div class="gps-hint">' +
        '<p>야외 주차장이면 GPS를 저장해 두세요. 지도로 바로 안내해 드려요.</p>' +
        '<button type="button" class="btn btn-gps" id="heroGps">GPS 잡기</button>' +
      '</div>';

    el.hero.innerHTML =
      '<p class="hero-tagline"><span class="live-dot" aria-hidden="true"></span>현재 내 차 위치</p>' +
      placeHtml +
      heroPlaceNameHtml(s) +
      '<p class="hero-sub"><strong id="heroElapsed">' + esc(fmtElapsed(Date.now() - s.parkedAt)) + '</strong>' +
        ' 주차 · ' + esc(fmtWhen(s.parkedAt)) + '</p>' +
      (tagsHtml ? '<div class="hero-tags">' + tagsHtml + '</div>' : '') +
      memoHtml + photosHtml + timerHtml + mapHtml +
      '<div class="hero-actions">' +
        '<button type="button" class="btn btn-share" id="btnShare">위치 공유</button>' +
        '<button type="button" class="btn btn-exit" id="btnExit">출차 완료</button>' +
      '</div>' +
      '<button type="button" class="hero-edit" id="btnEdit">위치 수정</button>';

    $('btnShare').addEventListener('click', shareSpot);
    $('btnExit').addEventListener('click', completeExit);
    $('btnEdit').addEventListener('click', startEdit);
    var heroGps = $('heroGps');
    if (heroGps) heroGps.addEventListener('click', heroGrabGps);
    var btnNotify = $('btnNotify');
    if (btnNotify) btnNotify.addEventListener('click', askNotifyPermission);

    renderHeroPhotos(s);
    tick();
    tickElapsed();
  }

  /* 저장된 위치 이름: 사진·GPS로만 저장했을 때도 어디였는지 바로 보여 준다 */
  function heroPlaceNameHtml(s) {
    var gps = s.gps;
    if (!gps) return '';
    var label = gps.placeName || '';
    if (!label) return '';
    return '<p class="hero-place-name" id="heroPlaceName">📍 ' + esc(label) + '</p>';
  }

  function mapRowHtml(gps) {
    return '<div class="map-row">' +
      '<a class="map-btn map-kakao" data-map="kakao" target="_blank" rel="noopener" href="' + esc(mapUrl('kakao', gps)) + '">카카오맵</a>' +
      '<a class="map-btn map-naver" data-map="naver" target="_blank" rel="noopener" href="' + esc(mapUrl('naver', gps)) + '">네이버지도</a>' +
      '<a class="map-btn map-google" data-map="google" target="_blank" rel="noopener" href="' + esc(mapUrl('google', gps)) + '">구글지도</a>' +
      '</div>';
  }

  function mapUrl(kind, gps) {
    var lat = gps.lat, lng = gps.lng;
    if (kind === 'kakao') return 'https://map.kakao.com/link/to/' + encodeURIComponent('내 차 위치') + ',' + lat + ',' + lng;
    if (kind === 'naver') return 'https://map.naver.com/p?c=' + lng + ',' + lat + ',18,0,0,0,dh';
    return 'https://www.google.com/maps/search/?api=1&query=' + lat + ',' + lng;
  }

  function renderHeroPhotos(s) {
    var box = $('heroPhotos');
    if (!box) return;
    (s.photos || []).slice(0, MAX_PHOTOS).forEach(function (id, idx) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'hero-photo';
      b.setAttribute('data-photo-index', String(idx));
      b.innerHTML = '<img alt="주차 위치 사진 ' + (idx + 1) + ' (크게 보기)">';
      box.appendChild(b);
      b.addEventListener('click', function () { openPhoto(idx); });
      PhotoStore.get(id).then(function (url) {
        if (!url) return;
        var img = b.querySelector('img');
        if (img) { img.src = url; }
      });
    });
  }

  function heroGrabGps() {
    if (!navigator.geolocation) { toast('이 브라우저에서는 GPS를 쓸 수 없어요.'); return; }
    var btn = $('heroGps');
    if (btn) { btn.disabled = true; btn.textContent = '찾는 중…'; }
    navigator.geolocation.getCurrentPosition(function (pos) {
      var c = pos.coords;
      state.active.gps = {
        lat: Math.round(c.latitude * 1e6) / 1e6,
        lng: Math.round(c.longitude * 1e6) / 1e6,
        acc: Math.round(c.accuracy || 0),
        at: Date.now(),
        source: 'gps'
      };
      persist();
      render();
      toast('GPS 위치를 저장했어요');
      var saved = state.active.gps;
      var token = ++placeToken;
      resolvePlace(saved.lat, saved.lng).then(function (result) {
        if (token !== placeToken || !state.active || state.active.gps !== saved) return;
        if (!result || !result.placeName) return;
        saved.placeName = result.placeName;
        saved.address = result.address || '';
        persist();
        renderHero();
        renderHistory();
      });
    }, function () {
      if (btn) { btn.disabled = false; btn.textContent = 'GPS 잡기'; }
      toast('위치를 가져오지 못했어요. 잠시 후 다시 시도해 주세요.');
    }, { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 });
  }

  /* ───────────────────────── 타이머 & 경과 시간 ───────────────────────── */
  function startTick() {
    if (tickHandle) clearInterval(tickHandle);
    tickHandle = setInterval(tick, 1000);
  }

  function tick() {
    var s = state.active;
    if (!s) return;
    tickElapsed();
    if (!s.freeMinutes) return;
    var box = $('timerBox');
    if (!box) return;
    var end = s.parkedAt + s.freeMinutes * 60000;
    var now = Date.now();
    var left = end - now;
    var valueEl = $('timerValue');
    var stateEl = $('timerState');
    var noteEl = $('timerNote');
    var fill = $('timerFill');
    var total = s.freeMinutes * 60000;
    var usedPct = Math.max(0, Math.min(100, ((total - left) / total) * 100));

    box.classList.toggle('is-warn', left > 0 && left <= 10 * 60000);
    box.classList.toggle('is-over', left <= 0);

    if (left > 0) {
      valueEl.textContent = '남은 ' + fmtRemain(left);
      if (stateEl) stateEl.textContent = left <= 10 * 60000 ? '곧 끝나요' : '';
      if (noteEl) noteEl.textContent = left <= 10 * 60000
        ? '10분 안에 나가야 무료예요.' : fmtWhen(end) + '까지 무료예요.';
      if (fill) fill.style.width = usedPct + '%';
    } else {
      valueEl.textContent = '무료시간 초과 +' + fmtRemain(-left);
      if (stateEl) stateEl.textContent = '초과';
      if (noteEl) noteEl.textContent = '추가 요금이 나올 수 있어요. 서둘러 출차하세요.';
      if (fill) fill.style.width = '100%';
      if (!s.notified && s.notifyWanted) {
        s.notified = true;
        persist();
        fireNotification(s);
      }
    }
    var btnNotify = $('btnNotify');
    if (btnNotify) {
      if (s.notifyWanted && 'Notification' in window && Notification.permission === 'granted') {
        btnNotify.hidden = true;
      } else if ('Notification' in window && Notification.permission === 'denied') {
        btnNotify.hidden = true;
      } else {
        btnNotify.hidden = false;
        btnNotify.textContent = '무료시간 다 되면 알림 받기';
      }
    }
  }

  function tickElapsed() {
    var s = state.active;
    if (!s) return;
    var e = $('heroElapsed');
    if (e) e.textContent = fmtElapsed(Date.now() - s.parkedAt);
  }

  function askNotifyPermission() {
    if (!('Notification' in window)) { toast('이 브라우저는 알림을 지원하지 않아요.'); return; }
    Notification.requestPermission().then(function (perm) {
      if (perm === 'granted') {
        state.active.notifyWanted = true;
        state.active.notified = false;
        persist();
        toast('무료시간이 끝나면 알려드릴게요');
      } else {
        toast('알림이 꺼져 있어요. 앱을 열어 두면 화면에서 확인할 수 있어요.');
      }
      tick();
    }).catch(function () { toast('알림을 켜지 못했어요.'); });
  }

  function fireNotification(s) {
    try {
      if (!('Notification' in window) || Notification.permission !== 'granted') return;
      var n = new Notification('무료주차 시간이 끝났어요', {
        body: s.floor + ' · ' + s.pillar + ' — 무료시간이 지났어요. 서둘러 출차하세요.',
        tag: 'pss-timer',
        icon: './icons/icon-192.png'
      });
      setTimeout(function () { try { n.close(); } catch (e) {} }, 20000);
    } catch (e) { /* 알림 실패는 무시 */ }
  }

  /* ───────────────────────── 공유 ───────────────────────── */
  function buildShareText(s) {
    var lines = [];
    lines.push('🚗 내 차 위치');
    if (s.floor) lines.push('층: ' + s.floor);
    if (s.pillar) lines.push('기둥·구역: ' + s.pillar);
    if (!s.floor && !s.pillar) lines.push('자리: ' + spotLabel(s));
    lines.push('주차: ' + fmtWhen(s.parkedAt) + ' (' + fmtElapsed(Date.now() - s.parkedAt) + ')');
    if (s.gps && s.gps.placeName) lines.push('위치: ' + s.gps.placeName);
    else if (s.gps && s.gps.address) lines.push('위치: ' + s.gps.address);
    if (s.tags && s.tags.length) lines.push('표시: ' + s.tags.join(', '));
    if (s.memo) lines.push('메모: ' + s.memo);
    if (s.freeMinutes) {
      var end = s.parkedAt + s.freeMinutes * 60000;
      var left = end - Date.now();
      lines.push('무료주차: ' + fmtFreeLabel(s.freeMinutes) + (left > 0 ? ' · 남은 ' + fmtRemain(left) : ' · 초과 ' + fmtRemain(-left)));
    }
    if (s.gps) lines.push('지도: ' + mapUrl('kakao', s.gps));
    lines.push('— 주차 위치 저장');
    return lines.join('\n');
  }

  function shareSpot() {
    var s = state.active;
    if (!s) return;
    var text = buildShareText(s);
    var fallback = function () {
      copyText(text).then(function () {
        toast('위치를 복사했어요. 붙여넣기로 보내세요');
      }).catch(function () {
        toast('복사하지 못했어요. 화면을 길게 눌러 복사해 주세요.');
      });
    };
    if (navigator.share) {
      navigator.share({ title: '내 차 위치', text: text }).then(function () {
        toast('위치를 공유했어요');
      }).catch(function (err) {
        if (err && err.name === 'AbortError') return; // 사용자가 취소
        fallback();
      });
      return;
    }
    fallback();
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).catch(function () { return legacyCopy(text); });
    }
    return Promise.resolve(legacyCopy(text));
  }
  function legacyCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    if (!ok) throw new Error('copy failed');
    return true;
  }

  /* ───────────────────────── 출차 완료 / 기록 ───────────────────────── */
  function completeExit() {
    var s = state.active;
    if (!s) return;
    s.leftAt = Date.now();
    var snapshot = s;
    state.active = null;
    pushHistory(snapshot);
    persist();
    resetForm();
    render();
    toast('출차 완료! 기록에 남겨 뒀어요', '실행취소', function () {
      var last = state.history.find(function (h) { return h.id === snapshot.id; });
      if (!last) return;
      state.history = state.history.filter(function (h) { return h.id !== snapshot.id; });
      delete last.leftAt;
      state.active = last;
      if (!state.active.tags) state.active.tags = [];
      if (!state.active.photos) state.active.photos = [];
      persist();
      render();
      toast('출차를 취소했어요');
    });
  }

  function spotLabel(spot) {
    var parts = [];
    if (spot && spot.floor) parts.push(spot.floor);
    if (spot && spot.pillar) parts.push(spot.pillar);
    if (parts.length) return parts.join(' ');
    if (spot && (spot.photos || []).length) return '사진으로 저장한 자리';
    if (spot && spot.gps) return 'GPS로 저장한 자리';
    return '저장한 자리';
  }

  function reuseSpot(id) {
    var item = state.history.find(function (h) { return h.id === id; });
    if (!item) return;
    if (state.active) {
      state.active.leftAt = Date.now();
      pushHistory(state.active);
    }
    state.history = state.history.filter(function (h) { return h.id !== id; });
    cleanupPhotos(item);
    state.active = {
      id: uid(),
      floor: item.floor,
      pillar: item.pillar,
      tags: (item.tags || []).slice(),
      memo: item.memo || '',
      parkedAt: Date.now(),
      photos: [],
      gps: item.gps || null,
      freeMinutes: item.freeMinutes || null,
      notified: false,
      fromReuse: true
    };
    persist();
    resetForm();
    render();
    window.scrollTo({ top: 0, behavior: 'smooth' });
    toast(spotLabel(item) + '에 다시 주차했어요');
  }

  function deleteHistory(id) {
    var item = state.history.find(function (h) { return h.id === id; });
    if (!item) return;
    var idx = state.history.findIndex(function (h) { return h.id === id; });
    state.history.splice(idx, 1);
    persist();
    render();
    toast('기록을 지웠어요', '실행취소', function () {
      clearTimeout(deleteHistory._gc);
      state.history.splice(Math.min(idx, state.history.length), 0, item);
      persist();
      render();
    });
    clearTimeout(deleteHistory._gc);
    deleteHistory._gc = setTimeout(function () {
      var still = state.history.some(function (h) { return h.id === item.id; });
      if (!still) cleanupPhotos(item);
    }, 6000);
  }

  /* 최근 기록: 주차 중인 자리(state.active)도 맨 위에 "주차 중"으로 함께 보여 준다.
     히어로와 기록 목록이 서로 다른 말을 하지 않게 하는 것이 이 함수의 역할이다. */
  function renderHistory() {
    el.historyList.innerHTML = '';
    var active = state.active;
    var total = (active ? 1 : 0) + state.history.length;
    el.historyCount.textContent = String(total);
    el.historyEmpty.hidden = total > 0;
    if (!total) return;

    if (active) el.historyList.appendChild(historyItemEl(active, true));
    state.history.forEach(function (h) {
      el.historyList.appendChild(historyItemEl(h, false));
    });
  }

  function hasGpsCoords(spot) {
    return !!(spot && spot.gps && spot.gps.lat != null && spot.gps.lng != null);
  }

  function historyItemEl(h, isActive) {
    var li = document.createElement('li');
    li.className = 'history-item' + (isActive ? ' is-active' : '');
    li.setAttribute('data-id', h.id);

    var meta = [];
    if (h.tags && h.tags.length) meta.push(h.tags.join(' · '));
    if (h.memo) meta.push(h.memo);
    if (h.photos && h.photos.length) meta.push('사진 ' + h.photos.length + '장');
    if (h.gps) meta.push('GPS 저장됨');

    var solo = spotLabel(h);
    var body =
      '<span class="history-top">' +
        (isActive ? '<span class="live-badge">주차 중</span>' : '') +
        (h.floor ? '<span class="floor-badge">' + esc(h.floor) + '</span>' : '') +
        (h.pillar
          ? '<span class="history-pillar">' + esc(h.pillar) + '</span>'
          : ((h.floor && solo === String(h.floor)) ? ''   /* 층 이름을 두 번 쓰지 않는다 */
            : '<span class="history-pillar history-pillar-solo">' + esc(solo) + '</span>')) +
        '<span class="history-when">' + esc(fmtWhen(h.parkedAt)) + '</span>' +
      '</span>' +
      (h.gps && h.gps.placeName ? '<span class="history-place">📍 ' + esc(h.gps.placeName) + '</span>' : '') +
      (meta.length ? '<span class="history-meta">' + esc(meta.join(' · ')) + '</span>' : '');

    if (hasGpsCoords(h)) {
      /* 지도로 안내할 수 있는 기록: 누르면 어떤 지도로 갈지 고르는 창이 열린다 */
      var open = document.createElement('button');
      open.type = 'button';
      open.className = 'history-open';
      open.setAttribute('data-act', 'nav');
      open.setAttribute('aria-label',
        (isActive ? '주차 중인 자리' : spotLabel(h)) + ' — 어떤 지도로 안내받을지 고르기');
      open.innerHTML = body + '<span class="history-hint">🗺️ 누르면 지도 안내</span>';
      open.addEventListener('click', function () { openNavChoice(h, isActive); });
      li.appendChild(open);
    } else {
      var plain = document.createElement('div');
      plain.className = 'history-open is-static';
      plain.innerHTML = body;
      li.appendChild(plain);
    }

    /* 주차 중인 자리는 지도 안내만 연다. 실수로 지우거나 다시 주차하지 않도록
       여기 다시 주차·삭제 버튼은 지난 기록에만 둔다. */
    if (!isActive) {
      var actions = document.createElement('div');
      actions.className = 'history-actions';
      actions.innerHTML =
        '<button type="button" class="btn btn-reuse" data-act="reuse">여기 다시 주차</button>' +
        '<button type="button" class="btn btn-del" data-act="del">삭제</button>';
      actions.querySelector('[data-act="reuse"]').addEventListener('click', function () { reuseSpot(h.id); });
      actions.querySelector('[data-act="del"]').addEventListener('click', function () { deleteHistory(h.id); });
      li.appendChild(actions);
    }
    return li;
  }

  /* ───────────────── 어떤 지도로 안내받을까요? ───────────────── */
  function openNavChoice(spot, isActive) {
    if (!hasGpsCoords(spot)) return;
    var gps = spot.gps;
    var label = (isActive ? '주차 중 · ' : '') + spotLabel(spot);
    el.navSpot.textContent = gps.placeName ? '📍 ' + gps.placeName : label;
    var meta = [];
    if (isActive) meta.push('주차 중');
    if (spot.floor) meta.push(spot.floor);
    if (spot.pillar) meta.push(spot.pillar);
    meta.push(fmtWhen(spot.parkedAt));
    el.navSpotMeta.textContent = meta.join(' · ');
    el.navKakao.setAttribute('href', mapUrl('kakao', gps));
    el.navNaver.setAttribute('href', mapUrl('naver', gps));
    el.navGoogle.setAttribute('href', mapUrl('google', gps));
    el.navModal.hidden = false;
    document.body.classList.add('nav-open');
    el.navSheet.focus();
  }

  function closeNavChoice() {
    el.navModal.hidden = true;
    document.body.classList.remove('nav-open');
  }

  /* ───────────────────────── 사진 크게 보기 / 삭제 ───────────────────────── */
  function openPhoto(idx) {
    var s = state.active;
    if (!s || !s.photos || !s.photos[idx]) return;
    activePhotoIndex = idx;
    PhotoStore.get(s.photos[idx]).then(function (url) {
      if (!url) return;
      el.modalImg.src = url;
      el.modal.hidden = false;
    });
  }
  function closeModal() {
    el.modal.hidden = true;
    el.modalImg.removeAttribute('src');
  }
  function deleteActivePhoto() {
    var s = state.active;
    if (!s || !s.photos[activePhotoIndex]) return;
    var id = s.photos[activePhotoIndex];
    s.photos.splice(activePhotoIndex, 1);
    persist();
    PhotoStore.del(id);
    closeModal();
    renderHero();
    toast('사진을 지웠어요');
  }

  /* ───────────────────────── 시작 ───────────────────────── */
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
