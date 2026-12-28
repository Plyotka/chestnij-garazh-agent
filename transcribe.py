# -*- coding: utf-8 -*-
"""
Транскрибация звонков «Честный Гараж» — своя замена Войси (Yandex SpeechKit v3).

Войси берёт 500 ₽/час; SpeechKit general:rc — ~36 ₽/час (0,1515 ₽/15 с).
При нашем объёме (~9 ч звонков/мес) это ~330 ₽/мес вместо ~4600 ₽/мес.

Каждый прогон:
1. Берёт из amo свежие звонки (заметки call_in/call_out за LOOKBACK_H часов).
2. Пропускает обработанные (state-файл) и покрытые расшифровкой
   (Войси или наша — сопоставление звонок↔расшифровка по ближайшему времени).
3. Скачивает запись с АТС (ссылка в params.link заметки звонка).
4. Стерео → делит каналы ffmpeg (канал = спикер, точность 100%);
   моно → speakerLabeling SpeechKit (до 2 спикеров, режим FULL_DATA).
5. Пишет заметку «Расшифровка … (авто, SpeechKit)» в сделку — формат как у
   Войси, razbor.py читает её без изменений (ищет «расшифровка» в тексте).

Режимы (env TRANSCRIBE_MODE):
  diag   — один свежий звонок end-to-end, печать формата/каналов/текста,
           в amo НЕ пишем. Инструмент A/B-сравнения с Войси.
  shadow — полный проход, расшифровки только в лог, в amo НЕ пишем
           (параллельная работа с Войси без мусора в CRM).
  live   — пишем заметки в amo. FILL_GAPS_ONLY=true (по умолч.): только
           звонки старше GAP_MIN_AGE_MIN минут — Войси успевает первым,
           мы закрываем пропуски. FILL_GAPS_ONLY=false — после отключения
           Войси: транскрибируем всё сразу.

Env: AMO_TOKEN, YC_API_KEY, YC_FOLDER_ID — обязательные (в diag/shadow/live).
     TRANSCRIBE_MODE (default shadow), FILL_GAPS_ONLY (default true),
     STT_MODEL (default general:rc), MIN_DUR_SEC (default 8),
     LOOKBACK_H (default 26), MAX_CALLS_PER_RUN (default 10).
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime

from razbor import MSK, amo, amo_get, clean_text, log, note_text

AMO_TOKEN = os.environ.get("AMO_TOKEN", "")
YC_API_KEY = os.environ.get("YC_API_KEY", "")
YC_FOLDER_ID = os.environ.get("YC_FOLDER_ID", "")
MODE = os.environ.get("TRANSCRIBE_MODE", "shadow").lower()
FILL_GAPS_ONLY = os.environ.get("FILL_GAPS_ONLY", "true").lower() == "true"
STT_MODEL = os.environ.get("STT_MODEL", "general:rc")
MIN_DUR_SEC = int(os.environ.get("MIN_DUR_SEC", "8"))
LOOKBACK_H = int(os.environ.get("LOOKBACK_H", "26"))
MAX_CALLS_PER_RUN = int(os.environ.get("MAX_CALLS_PER_RUN", "10"))
GAP_MIN_AGE_MIN = int(os.environ.get("GAP_MIN_AGE_MIN", "20"))

STT_BASE = "https://stt.api.cloud.yandex.net"
STT_URL = STT_BASE + "/stt/v3/recognizeFileAsync"
STT_RESULTS_URL = STT_BASE + "/stt/v3/getRecognition"
OP_URL = "https://operation.api.cloud.yandex.net/operations/"
POLL_SEC = 5
# 27–28.12: после инцидента Yandex Cloud операции SpeechKit висли >300 с.
# Даём 15 минут: очередь Яндекса просела, но операции досчитывались позже.
POLL_TIMEOUT = int(os.environ.get("STT_POLL_TIMEOUT", "900"))
MAX_AUDIO_BYTES = 30 * 1024 * 1024
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "transcribe_state.json")
OUR_MARK = "SpeechKit"  # маркер наших заметок (поиск/отладка)


class EmptyRecording(Exception):
    """АТС отдала пустое тело: записи нет (не писалась/истекла срок)."""


# ---------- чистые функции (тестируются без сети) ----------

def detect_audio_format(data):
    """Формат по magic bytes → значение containerAudioType SpeechKit."""
    if not data or len(data) < 12:
        return None
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "WAV"
    if data[:4] == b"OggS":
        return "OGG_OPUS"
    if data[:3] == b"ID3" or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "MP3"
    return None


def parse_segments(events):
    """События v3 (getRecognition) → сегменты [{tag, start_ms, text}].

    Берём события final (текст + channelTag спикера + время), затем
    подменяем текст нормализованным из finalRefinement по finalIndex.
    """
    finals, refinements, counters = [], {}, {}
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        ev = ev.get("result") or ev  # REST кладёт событие в {"result": …}
        fin = ev.get("final")
        if fin:
            alts = fin.get("alternatives") or []
            text, start_ms = "", None
            if alts:
                text = (alts[0].get("text") or "").strip()
                words = alts[0].get("words") or []
                start_ms = (alts[0].get("startTimeMs")
                            or (words[0].get("startTimeMs") if words else None))
            tag = fin.get("channelTag") or ev.get("channelTag")
            tag = None if tag in (None, "") else str(tag)
            # finalIndex — НУМЕРАЦИЯ ВНУТРИ КАНАЛА (у каждого спикера своя),
            # берём из audioCursors финала; нет — свой счётчик по каналу
            idx = (ev.get("audioCursors") or {}).get("finalIndex")
            if idx is None:
                idx = counters.get(tag, 0)
            idx = int(idx)
            counters[tag] = idx + 1
            finals.append({"tag": tag, "idx": idx,
                           "start_ms": int(start_ms or 0), "text": text})
            continue
        ref = ev.get("finalRefinement") or {}
        ntext = ref.get("normalizedText") or {}
        alts = ntext.get("alternatives") or []
        if alts and (alts[0].get("text") or "").strip():
            rtag = ntext.get("channelTag") or ev.get("channelTag")
            rtag = None if rtag in (None, "") else str(rtag)
            refinements[(rtag, int(ref.get("finalIndex") or 0))] = \
                alts[0]["text"].strip()
    segs = []
    for f in finals:
        # нормализованный текст ищем по (канал, индекс) — глобальный индекс
        # склеивал чужие реплики (баг первого прогона 30.11)
        text = refinements.get((f["tag"], f["idx"]), f["text"])
        if text:
            segs.append({"tag": f["tag"], "start_ms": f["start_ms"], "text": text})
    segs.sort(key=lambda s: s["start_ms"])
    return segs


def group_turns(segments):
    """Сегменты → реплики: склеиваем подряд идущие куски одного спикера."""
    turns = []
    for s in segments:
        if turns and turns[-1]["tag"] == s["tag"]:
            turns[-1]["text"] += " " + s["text"]
        else:
            turns.append({"tag": s["tag"], "text": s["text"]})
    return turns


def build_note(direction, phone, turns):
    """Текст заметки в формате Войси: заголовок + реплики через тире.
    Слово «Расшифровка» обязательно — по нему razbor.py находит текст."""
    kind = "входящего" if direction == "call_in" else "исходящего"
    lines = [f"Расшифровка {kind} звонка от {phone or '—'} "
             f"(авто, {OUR_MARK}):"]
    lines += [f"— {t['text']}" for t in turns if t["text"]]
    return "\n".join(lines)


def covered_call_ids(calls, notes):
    """Звонки, по которым расшифровка УЖЕ есть (Войси или наша).

    Каждую расшифровку привязываем к ближайшему ПРЕДЫДУЩЕМУ звонку
    (допуск 10 мин на опоздание заметки) — так две расшифровки двух
    разговоров подряд не «съедают» друг друга.
    """
    covered = set()
    call_list = sorted((c for c in calls if c.get("id")),
                       key=lambda c: c.get("created_at") or 0)
    trans = [n for n in notes
             if "расшифровка" in (note_text(n) or "").lower()]
    for t in sorted(trans, key=lambda n: n.get("created_at") or 0):
        ts = t.get("created_at") or 0
        cand = [c for c in call_list
                if c["id"] not in covered
                and (c.get("created_at") or 0) <= ts + 600]
        if cand:
            covered.add(cand[-1]["id"])
    return covered


def should_transcribe(call, now_ts, mode=MODE, gaps_only=FILL_GAPS_ONLY):
    """(bool, причина) — брать ли звонок в работу (без проверки покрытия)."""
    dur = int((call.get("params") or {}).get("duration") or 0)
    if dur < MIN_DUR_SEC:
        return False, f"короткий ({dur}с < {MIN_DUR_SEC}с)"
    if not (call.get("params") or {}).get("link"):
        return False, "нет ссылки на запись"
    if mode == "live" and gaps_only:
        age_min = (now_ts - (call.get("created_at") or 0)) / 60.0
        if age_min < GAP_MIN_AGE_MIN:
            return False, f"свежий ({int(age_min)} мин) — окно для Войси"
    return True, "ok"


# ---------- сеть ----------

def yc_http(method, url, body=None, timeout=60, tries=3, raw=False):
    """HTTP к SpeechKit/Operations с авторизацией Api-Key (razbor.http
    умеет только Bearer). raw=True — вернуть тело строкой (getRecognition
    отдаёт поток JSON-событий, а не один объект)."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    last_err = None
    for i in range(tries):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Api-Key {YC_API_KEY}")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw_text = r.read().decode("utf-8")
                if raw:
                    return raw_text
                return json.loads(raw_text) if raw_text else {}
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8")[:300]
            except Exception:
                pass
            last_err = f"HTTP {e.code}: {detail}"
            if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                time.sleep(5 * (i + 1))
                continue
            raise RuntimeError(f"{method} {url} -> {last_err}")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = str(e)
            if i < tries - 1:
                time.sleep(5 * (i + 1))
                continue
            raise RuntimeError(f"{method} {url} -> {last_err}")
    raise RuntimeError(last_err or "unknown http error")


def stt_start(content, container, speakers):
    body = {
        "content": base64.b64encode(content).decode(),
        "recognitionModel": {
            "model": STT_MODEL,
            "audioFormat": {"containerAudio": {"containerAudioType": container}},
            "textNormalization": {"textNormalization": "TEXT_NORMALIZATION_ENABLED",
                                  "profanityFilter": False, "literatureText": True},
            "languageRestriction": {"restrictionType": "WHITELIST",
                                    "languageCode": ["ru-RU"]},
            "audioProcessingType": "FULL_DATA",
        },
    }
    if speakers:
        body["speakerLabeling"] = {"speakerLabeling": "SPEAKER_LABELING_ENABLED"}
    d = yc_http("POST", STT_URL, body=body, timeout=120)
    op_id = d.get("id")
    if not op_id:
        raise RuntimeError(f"STT не вернул id операции: {str(d)[:200]}")
    return op_id


def stt_wait(op_id):
    deadline = time.time() + POLL_TIMEOUT
    while time.time() < deadline:
        time.sleep(POLL_SEC)
        d = yc_http("GET", OP_URL + op_id, timeout=30)
        if d.get("done"):
            if d.get("error"):
                raise RuntimeError(f"STT ошибка: {str(d['error'])[:250]}")
            return d
    raise TimeoutError(f"STT операция {op_id} не завершилась за {POLL_TIMEOUT}с")


def stt_result(op_id):
    """События распознавания: getRecognition отдаёт поток JSON-объектов
    (по событию на строку/кусок). Терпимо парсим оба варианта."""
    raw_text = yc_http("GET", f"{STT_RESULTS_URL}?operationId={op_id}",
                       timeout=60, raw=True)
    try:
        d = json.loads(raw_text)
        return d if isinstance(d, list) else [d]
    except ValueError:
        events = []
        for line in raw_text.splitlines():
            line = line.strip().rstrip(",")
            if not line or line in "[]":
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        return events


def download_recording(link):
    """Запись с АТС. proxyapi может отдать JSON со ссылкой внутри —
    тогда скачиваем по ней. Возвращает байты аудио."""
    raw = _fetch(link)
    if raw[:1] == b"{":
        try:
            meta = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            meta = {}
        inner = next((meta[k] for k in ("url", "link", "file", "record", "src")
                      if isinstance(meta.get(k), str) and meta[k].startswith("http")), None)
        if inner:
            log(f"    proxyapi вернул JSON, скачиваю по вложенной ссылке")
            raw = _fetch(inner)
    if len(raw) < 200:
        raise EmptyRecording(f"АТС отдала {len(raw)} байт")
    if len(raw) > MAX_AUDIO_BYTES:
        raise RuntimeError(f"запись слишком большая ({len(raw)} байт)")
    return raw


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "chg-transcribe/1.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read()


def ffprobe_channels(data, fmt):
    """Число каналов через ffprobe; None — определить не удалось."""
    ext = {"WAV": ".wav", "MP3": ".mp3", "OGG_OPUS": ".ogg"}.get(fmt, ".bin")
    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f:
            f.write(data)
            path = f.name
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=channels", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=60)
        os.unlink(path)
        return int(out.stdout.strip())
    except Exception:
        return None


def split_stereo(data, fmt):
    """Стерео → два моно-WAV (левый/правый канал). None — не вышло."""
    ext = {"WAV": ".wav", "MP3": ".mp3", "OGG_OPUS": ".ogg"}.get(fmt, ".bin")
    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f:
            f.write(data)
            src = f.name
        outs = []
        for ch in (0, 1):
            dst = src + f".ch{ch}.wav"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", src,
                 "-map_channel", f"0.0.{ch}", "-ac", "1",
                 "-sample_fmt", "s16", dst],
                check=True, capture_output=True, timeout=120)
            outs.append(open(dst, "rb").read())
            os.unlink(dst)
        os.unlink(src)
        return outs
    except Exception as e:
        log(f"    стерео-разделение не удалось ({e}) — иду в моно с разметкой")
        return None


def transcribe_audio(data):
    """Байты записи → реплики [{tag, text}]. Стерео — по каналам,
    моно — speakerLabeling. Формат определяем по magic bytes."""
    fmt = detect_audio_format(data)
    if not fmt:
        raise RuntimeError(f"неизвестный формат записи (первые байты: {data[:8]!r})")
    channels = ffprobe_channels(data, fmt)
    log(f"    формат {fmt}, каналов: {channels or '?'}, {len(data)//1024} КБ")
    if channels == 2:
        parts = split_stereo(data, fmt)
        if parts:
            segs = []
            for tag, mono in enumerate(parts):
                op = stt_start(mono, "WAV", speakers=False)
                stt_wait(op)
                segs += [{**s, "tag": str(tag)}
                         for s in parse_segments(stt_result(op))]
            return group_turns(segs), fmt, 2
    op = stt_start(data, fmt, speakers=True)
    stt_wait(op)
    return group_turns(parse_segments(stt_result(op))), fmt, 1


# ---------- amo ----------

def recent_calls(now_ts):
    # ВАЖНО: /api/v4/leads/notes ИГНОРИРУЕТ filter[created_at] и
    # order[created_at] (проверено 30.11: отдаёт всё с начала времён по
    # возрастанию; работает только filter[note_type]) — поэтому листаем
    # ВСЕ страницы и отсекаем окно на клиенте. Всего звонков ~700 (3 стр.).
    frm = now_ts - LOOKBACK_H * 3600
    out, page = [], 1
    while page <= 20:
        d = amo_get(f"/api/v4/leads/notes?limit=250&page={page}"
                    f"&filter[note_type][]=call_in&filter[note_type][]=call_out")
        batch = (d.get("_embedded") or {}).get("notes") or []
        if not batch:
            break
        out += [n for n in batch if (n.get("created_at") or 0) >= frm]
        if len(batch) < 250:
            break
        page += 1
    return out


def lead_notes(lead_id):
    d = amo_get(f"/api/v4/leads/{lead_id}/notes?limit=250")
    return (d.get("_embedded") or {}).get("notes") or []


def load_state():
    try:
        return json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:
        return {}


def save_state(st):
    # не раздуваем: последние 2000 звонков достаточно (окно 26 ч)
    items = sorted(st.items(), key=lambda kv: kv[1])[-2000:]
    json.dump(dict(items), open(STATE_FILE, "w", encoding="utf-8"))


# ---------- прогон ----------

def run():
    if not (AMO_TOKEN and YC_API_KEY and YC_FOLDER_ID):
        raise SystemExit("Нужны AMO_TOKEN, YC_API_KEY, YC_FOLDER_ID")
    now = datetime.now(MSK)
    now_ts = int(now.timestamp())
    log(f"=== Транскрибация (режим {MODE}, модель {STT_MODEL}, "
        f"gaps_only={FILL_GAPS_ONLY}) {now.strftime('%d.%m.%Y %H:%M')} ===")

    calls = recent_calls(now_ts)
    log(f"звонков за {LOOKBACK_H} ч: {len(calls)}")
    state = load_state()

    if MODE == "diag":
        # самый свежий звонок с записью и длительностью >= 30 с
        cand = [c for c in calls
                if int((c.get("params") or {}).get("duration") or 0) >= 30
                and (c.get("params") or {}).get("link")]
        if not cand:
            log("diag: свежих звонков с записью нет")
            return
        call = cand[-1]
        p = call.get("params") or {}
        log(f"diag: звонок {call['id']}, сделка {call.get('entity_id')}, "
            f"{p.get('duration')}с, {p.get('phone')}")
        data = download_recording(p["link"])
        fmt = detect_audio_format(data)
        log(f"    формат {fmt}, {len(data)//1024} КБ — отправляю в SpeechKit")
        op = stt_start(data, fmt, speakers=True)
        stt_wait(op)
        events = stt_result(op)
        log(f"--- СОБЫТИЯ STT: {len(events)} ---")
        for i, ev in enumerate(events):
            r = (ev.get("result") or ev) if isinstance(ev, dict) else {}
            cur = (r.get("audioCursors") or {}).get("finalIndex")
            if "final" in r:
                a = (r["final"].get("alternatives") or [{}])[0]
                log(f"  ev{i}: FINAL tag={r['final'].get('channelTag')} "
                    f"idx={cur} start={a.get('startTimeMs')} text={str(a.get('text'))[:70]!r}")
            elif "finalRefinement" in r:
                fr = r["finalRefinement"]
                nt = fr.get("normalizedText") or {}
                a = (nt.get("alternatives") or [{}])[0]
                log(f"  ev{i}: REFINE idx={fr.get('finalIndex')} "
                    f"tag={nt.get('channelTag')} text={str(a.get('text'))[:70]!r}")
            else:
                kind = next((k for k in r if k not in
                             ("sessionUuid", "audioCursors", "responseWallTimeMs",
                              "channelTag")), "?")
                log(f"  ev{i}: {kind}")
        turns = group_turns(parse_segments(events))
        text = build_note(call.get("note_type"), p.get("phone"), turns)
        log(f"--- расшифровка (реплик {len(turns)}) ---")
        print(text)
        log("--- diag: в amo НЕ пишем ---")
        return

    done_n, skipped, errors = 0, [], []
    consec_err = 0  # автоматический выключатель: сервис лежит — не жечь окно прогона
    notes_cache = {}
    for call in calls:
        cid = call.get("id")
        if consec_err >= 3:
            log("  3 ошибки подряд — прерываю прогон, продолжим со следующего")
            break
        if str(cid) in state:
            continue
        ok, why = should_transcribe(call, now_ts)
        if not ok:
            skipped.append({"call": cid, "reason": why})
            state[str(cid)] = now_ts  # короткие/без ссылки не перепроверяем
            continue
        lead_id = call.get("entity_id")
        if lead_id not in notes_cache:
            try:
                notes_cache[lead_id] = lead_notes(lead_id)
            except Exception as e:
                errors.append({"call": cid, "error": f"notes: {e}"})
                continue
        lead_calls = [n for n in notes_cache[lead_id]
                      if n.get("note_type") in ("call_in", "call_out")]
        if cid in covered_call_ids(lead_calls, notes_cache[lead_id]):
            state[str(cid)] = now_ts
            continue  # расшифровка уже есть (Войси или наша)

        p = call.get("params") or {}
        try:
            data = download_recording(p["link"])
            turns, fmt, ch = transcribe_audio(data)
            text = build_note(call.get("note_type"), p.get("phone"), turns)
            if len(turns) == 0 or len(clean_text(text)) < 60:
                log(f"  звонок {cid}: пустая расшифровка — пропуск")
                state[str(cid)] = now_ts
                continue
            if MODE == "live":
                amo("POST", f"/api/v4/leads/{lead_id}/notes",
                    [{"note_type": "common", "params": {"text": text}}])
                log(f"  звонок {cid} → сделка {lead_id}: расшифровка записана "
                    f"({len(turns)} реплик, {fmt}, кан. {ch})")
            else:
                log(f"  звонок {cid} → сделка {lead_id}: [shadow] {len(turns)} реплик, "
                    f"{fmt}, кан. {ch}; первые 120 символов: "
                    f"{clean_text(text)[:120]!r}")
            state[str(cid)] = now_ts
            done_n += 1
            consec_err = 0
            if done_n >= MAX_CALLS_PER_RUN:
                log(f"  лимит прогона ({MAX_CALLS_PER_RUN}) — остальное в следующий раз")
                break
        except EmptyRecording as e:
            age_h = (now_ts - (call.get("created_at") or 0)) / 3600.0
            if age_h > 12:
                # записи нет и не появится — не долбим АТС каждый прогон
                state[str(cid)] = now_ts
                skipped.append({"call": cid, "reason": f"записи нет на АТС ({e})"})
            else:
                # свежий звонок — запись могла ещё не опубликоваться, повторим
                errors.append({"call": cid, "error": f"запись не готова ({e})"})
                consec_err += 1
                log(f"  звонок {cid}: запись не готова ({e}), повторим")
        except Exception as e:
            errors.append({"call": cid, "error": str(e)[:250]})
            consec_err += 1
            log(f"  звонок {cid}: ОШИБКА {str(e)[:200]}")

    save_state(state)
    summary = {"run": now.strftime("%d.%m.%Y %H:%M"), "mode": MODE,
               "calls": len(calls), "transcribed": done_n,
               "skipped": len(skipped), "errors": len(errors),
               "error_details": errors}
    log(f"=== Итог: расшифровано {done_n}, пропущено {len(skipped)}, "
        f"ошибок {len(errors)} ===")
    print("SUMMARY_JSON:" + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    run()
