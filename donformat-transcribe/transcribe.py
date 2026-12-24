# -*- coding: utf-8 -*-
import base64
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

AMO_TOKEN = os.environ.get("AMO_TOKEN", "")
YC_API_KEY = os.environ.get("YC_API_KEY", "")
YC_FOLDER_ID = os.environ.get("YC_FOLDER_ID", "")
AMO_BASE = "https://donformat.amocrm.ru"
MODE = os.environ.get("TRANSCRIBE_MODE", "shadow").lower()
STT_MODEL = os.environ.get("STT_MODEL", "general:rc")
MIN_DUR_SEC = int(os.environ.get("MIN_DUR_SEC", "8"))
LOOKBACK_H = int(os.environ.get("LOOKBACK_H", "36"))
MAX_CALLS_PER_RUN = int(os.environ.get("MAX_CALLS_PER_RUN", "2"))
MSK = timezone(timedelta(hours=3))

STT_BASE = "https://stt.api.cloud.yandex.net"
STT_URL = STT_BASE + "/stt/v3/recognizeFileAsync"
STT_RESULTS_URL = STT_BASE + "/stt/v3/getRecognition"
OP_URL = "https://operation.api.cloud.yandex.net/operations/"
POLL_SEC, POLL_TIMEOUT = 5, int(os.environ.get("POLL_TIMEOUT", "1500"))
MAX_AUDIO_BYTES = 30 * 1024 * 1024
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "transcribe_state.json")
OUR_MARK = "SpeechKit"
CALL_ID_RE = re.compile(r"call_id=(\d+)")


class EmptyRecording(Exception):
    pass


def log(msg):
    print(f"[{datetime.now(MSK).strftime('%d.%m.%Y %H:%M:%S')}] {msg}", flush=True)


def clean_text(text):
    return re.sub(r"[\u00a0\u2007\u2009\u202f\u205f\u200b\u200c\u200d]", " ", text or "")


def note_text(note):
    params = note.get("params") or {}
    return (params.get("text") or params.get("message") or "").strip()


def http(method, url, token=None, body=None, tries=3, timeout=60, raw=False, api_key=False):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    last_error = None
    for attempt in range(tries):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "donformat-transcribe/1.0")
        if api_key:
            req.add_header("Authorization", f"Api-Key {token}")
        elif token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                payload = response.read().decode("utf-8")
                if raw:
                    return payload
                return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8")[:300]
            except Exception:
                pass
            last_error = f"HTTP {exc.code}: {detail}"
            if exc.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f"{method} {url} -> {last_error}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            if attempt < tries - 1:
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f"{method} {url} -> {last_error}")
    raise RuntimeError(last_error or "unknown http error")


def amo_get(path):
    return http("GET", AMO_BASE + path, token=AMO_TOKEN)


def amo(method, path, body):
    return http(method, AMO_BASE + path, token=AMO_TOKEN, body=body)


def detect_audio_format(data):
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
    finals, refinements, counters = [], {}, {}
    for event in events or []:
        if not isinstance(event, dict):
            continue
        result = event.get("result") or event
        final = result.get("final")
        if final:
            alternatives = final.get("alternatives") or []
            text, start_ms = "", None
            if alternatives:
                text = (alternatives[0].get("text") or "").strip()
                words = alternatives[0].get("words") or []
                start_ms = alternatives[0].get("startTimeMs")
                if start_ms is None and words:
                    start_ms = words[0].get("startTimeMs")
            tag = final.get("channelTag") or result.get("channelTag")
            tag = None if tag in (None, "") else str(tag)
            idx = (result.get("audioCursors") or {}).get("finalIndex")
            if idx is None:
                idx = counters.get(tag, 0)
            idx = int(idx)
            counters[tag] = idx + 1
            finals.append({"tag": tag, "idx": idx, "start_ms": int(start_ms or 0), "text": text})
            continue
        refinement = result.get("finalRefinement") or {}
        normalized = refinement.get("normalizedText") or {}
        alternatives = normalized.get("alternatives") or []
        if alternatives and (alternatives[0].get("text") or "").strip():
            tag = normalized.get("channelTag") or result.get("channelTag")
            tag = None if tag in (None, "") else str(tag)
            refinements[(tag, int(refinement.get("finalIndex") or 0))] = alternatives[0]["text"].strip()
    segments = []
    for final in finals:
        text = refinements.get((final["tag"], final["idx"]), final["text"])
        if text:
            segments.append({"tag": final["tag"], "start_ms": final["start_ms"], "text": text})
    segments.sort(key=lambda segment: segment["start_ms"])
    return segments


def group_turns(segments):
    turns = []
    for segment in segments:
        if turns and turns[-1]["tag"] == segment["tag"]:
            turns[-1]["text"] += " " + segment["text"]
        else:
            turns.append({"tag": segment["tag"], "text": segment["text"]})
    return turns


def speaker_label(tag, channels, mono_tags=()):
    if channels == 2:
        return "Клиент" if tag == "0" else "Менеджер"
    if tag in mono_tags:
        return f"Спикер {mono_tags.index(tag) + 1}"
    return "Спикер"


def build_note(call, turns, channels=None):
    params = call.get("params") or {}
    direction = "входящего" if call.get("note_type") == "call_in" else "исходящего"
    mono_tags = list(dict.fromkeys(turn["tag"] for turn in turns if turn["tag"] not in (None, "")))
    lines = [f"Расшифровка {direction} звонка от {params.get('phone') or '—'} "
             f"(авто, {OUR_MARK}; call_id={call.get('id')}):"]
    lines += [f"{speaker_label(turn['tag'], channels, mono_tags)}: {turn['text']}"
              for turn in turns if turn["text"]]
    return "\n".join(lines)


def covered_call_ids(calls, notes):
    covered = set()
    for note in notes:
        match = CALL_ID_RE.search(note_text(note))
        if match:
            covered.add(int(match.group(1)))
    call_list = sorted((call for call in calls if call.get("id")), key=lambda call: call.get("created_at") or 0)
    transcriptions = [note for note in notes if "расшифровка" in note_text(note).lower()]
    for transcription in sorted(transcriptions, key=lambda note: note.get("created_at") or 0):
        if CALL_ID_RE.search(note_text(transcription)):
            continue
        ts = transcription.get("created_at") or 0
        candidates = [call for call in call_list if call["id"] not in covered and (call.get("created_at") or 0) <= ts + 600]
        if candidates:
            covered.add(candidates[-1]["id"])
    return covered


def yc_http(method, url, body=None, timeout=60, tries=3, raw=False):
    return http(method, url, token=YC_API_KEY, body=body, timeout=timeout, tries=tries, raw=raw, api_key=True)


def stt_start(content, container, speakers):
    body = {
        "content": base64.b64encode(content).decode(),
        "recognitionModel": {
            "model": STT_MODEL,
            "audioFormat": {"containerAudio": {"containerAudioType": container}},
            "textNormalization": {
                "textNormalization": "TEXT_NORMALIZATION_ENABLED",
                "profanityFilter": False,
                "literatureText": True,
            },
            "languageRestriction": {"restrictionType": "WHITELIST", "languageCode": ["ru-RU"]},
            "audioProcessingType": "FULL_DATA",
        },
    }
    if speakers:
        body["speakerLabeling"] = {"speakerLabeling": "SPEAKER_LABELING_ENABLED"}
    response = yc_http("POST", STT_URL, body=body, timeout=120)
    operation_id = response.get("id")
    if not operation_id:
        raise RuntimeError(f"STT не вернул id операции: {str(response)[:200]}")
    return operation_id


def stt_wait(operation_id):
    deadline = time.time() + POLL_TIMEOUT
    while time.time() < deadline:
        time.sleep(POLL_SEC)
        response = yc_http("GET", OP_URL + operation_id, timeout=30)
        if response.get("done"):
            if response.get("error"):
                raise RuntimeError(f"STT ошибка: {str(response['error'])[:250]}")
            return response
    raise TimeoutError(f"STT операция {operation_id} не завершилась за {POLL_TIMEOUT}с")


def stt_result(operation_id):
    raw_text = yc_http("GET", f"{STT_RESULTS_URL}?operationId={operation_id}", timeout=60, raw=True)
    try:
        payload = json.loads(raw_text)
        return payload if isinstance(payload, list) else [payload]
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


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "donformat-transcribe/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise EmptyRecording("запись на АТС не найдена (404)") from exc
        raise


def download_recording(link):
    raw = _fetch(link)
    if raw[:1] == b"{":
        try:
            metadata = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            metadata = {}
        inner = next((metadata[key] for key in ("url", "link", "file", "record", "src")
                      if isinstance(metadata.get(key), str) and metadata[key].startswith("http")), None)
        if inner:
            raw = _fetch(inner)
    if len(raw) < 200:
        raise EmptyRecording(f"АТС отдала {len(raw)} байт")
    if len(raw) > MAX_AUDIO_BYTES:
        raise RuntimeError(f"запись слишком большая ({len(raw)} байт)")
    return raw


def ffprobe_channels(data, audio_format):
    extension = {"WAV": ".wav", "MP3": ".mp3", "OGG_OPUS": ".ogg"}.get(audio_format, ".bin")
    try:
        with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as temp:
            temp.write(data)
            path = temp.name
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=60)
        os.unlink(path)
        return int(result.stdout.strip())
    except Exception:
        return None


def split_stereo(data, audio_format):
    extension = {"WAV": ".wav", "MP3": ".mp3", "OGG_OPUS": ".ogg"}.get(audio_format, ".bin")
    try:
        with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as temp:
            temp.write(data)
            source = temp.name
        outputs = []
        for channel in (0, 1):
            destination = source + f".ch{channel}.wav"
            result = subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", source,
                 "-af", f"pan=mono|c0=c{channel}", "-ac", "1", "-sample_fmt", "s16", destination],
                capture_output=True, text=True, timeout=120)
            if result.returncode != 0:
                raise RuntimeError(result.stderr[-300:])
            with open(destination, "rb") as handle:
                outputs.append(handle.read())
            os.unlink(destination)
        os.unlink(source)
        return outputs
    except Exception as exc:
        log(f"    стерео-разделение не удалось ({exc}) — использую диаризацию")
        return None


def start_recognition(data):
    """Запускает операции SpeechKit и возвращает job для finish_recognition."""
    audio_format = detect_audio_format(data)
    if not audio_format:
        raise RuntimeError(f"неизвестный формат записи: {data[:8]!r}")
    channels = ffprobe_channels(data, audio_format)
    log(f"    формат {audio_format}, каналов: {channels or '?'}, {len(data)//1024} КБ")
    if channels == 2:
        parts = split_stereo(data, audio_format)
        if not parts:
            raise RuntimeError("не удалось разделить стереозапись на каналы")
        return {"audio_format": audio_format, "channels": 2,
                "operations": [stt_start(mono, "WAV", speakers=False) for mono in parts]}
    return {"audio_format": audio_format, "channels": 1,
            "operations": [stt_start(data, audio_format, speakers=True)]}


def finish_recognition(job):
    """Дожидается операций и собирает реплики. TimeoutError — операции ещё висят."""
    operations = job["operations"]
    for operation_id in operations:
        stt_wait(operation_id)
    segments = []
    if job["channels"] == 2:
        for tag, operation_id in enumerate(operations):
            segments += [{**segment, "tag": str(tag)} for segment in parse_segments(stt_result(operation_id))]
    else:
        segments = parse_segments(stt_result(operations[0]))
    return group_turns(segments), job["audio_format"], job["channels"]


def transcribe_audio(data):
    job = start_recognition(data)
    return finish_recognition(job)


def recent_calls(now_ts):
    since = now_ts - LOOKBACK_H * 3600
    calls, page = [], 1
    while page <= 20:
        response = amo_get(f"/api/v4/leads/notes?limit=250&page={page}"
                           "&filter[note_type][]=call_in&filter[note_type][]=call_out")
        batch = (response.get("_embedded") or {}).get("notes") or []
        calls += [note for note in batch if (note.get("created_at") or 0) >= since]
        if len(batch) < 250:
            break
        page += 1
    return sorted(calls, key=lambda call: call.get("created_at") or 0)


def lead_notes(lead_id):
    response = amo_get(f"/api/v4/leads/{lead_id}/notes?limit=250")
    return (response.get("_embedded") or {}).get("notes") or []


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return {}


def save_state(state):
    items = sorted(state.items(), key=lambda item: str(item[1]))[-2000:]
    with open(STATE_FILE, "w", encoding="utf-8") as handle:
        json.dump(dict(items), handle)


def pending_jobs(state):
    return (state.get("__pending__") or {}).items()


def store_pending(state, call_id, call, lead_id, job, now_ts):
    pending = state.setdefault("__pending__", {})
    pending[str(call_id)] = {"call": call, "lead_id": lead_id, "job": job, "ts": now_ts}


def finish_pending(state, now_ts):
    """Дожидается зависшие операции SpeechKit из прошлых прогонов."""
    pending = state.get("__pending__") or {}
    if not pending:
        return
    log(f"незавершённых операций с прошлых прогонов: {len(pending)}")
    for call_id, item in list(pending.items()):
        call, lead_id, job = item["call"], item["lead_id"], item["job"]
        try:
            turns, audio_format, channels = finish_recognition(job)
        except TimeoutError:
            log(f"  операция по звонку {call_id} ещё не завершилась — оставляем на следующий прогон")
            continue
        text = build_note(call, turns, channels)
        if not turns or len(clean_text(text)) < 60:
            log(f"  звонок {call_id}: текста мало, заметку не создаю")
            state[call_id] = now_ts
        elif MODE == "live":
            amo("POST", f"/api/v4/leads/{lead_id}/notes", [{"note_type": "common", "params": {"text": text}}])
            log(f"  звонок {call_id} → сделка {lead_id}: дописано {len(turns)} реплик ({audio_format}, {channels} кан.)")
            state[call_id] = now_ts
        else:
            log(f"  звонок {call_id} → сделка {lead_id}: [shadow] {len(turns)} реплик")
            state[call_id] = now_ts
        pending.pop(call_id, None)
    if not pending:
        state.pop("__pending__", None)


def run_diag(calls):
    candidates = [call for call in calls
                  if int((call.get("params") or {}).get("duration") or 0) >= 30
                  and (call.get("params") or {}).get("link")]
    if not candidates:
        log("diag: звонков с записью за выбранный период нет")
        return
    call = candidates[-1]
    params = call["params"]
    log(f"diag: звонок {call['id']}, сделка {call.get('entity_id')}, {params.get('duration')}с")
    turns, audio_format, channels = transcribe_audio(download_recording(params["link"]))
    text = build_note(call, turns, channels)
    log(f"--- diag: {len(turns)} реплик, {audio_format}, каналов {channels}; в amo НЕ пишем ---")
    print(text)


def run():
    if not (AMO_TOKEN and YC_API_KEY and YC_FOLDER_ID):
        raise SystemExit("Нужны AMO_TOKEN, YC_API_KEY, YC_FOLDER_ID")
    now_ts = int(datetime.now(MSK).timestamp())
    log(f"=== ДонФормат: транскрибация, режим {MODE}, модель {STT_MODEL}, окно {LOOKBACK_H} ч ===")
    calls = recent_calls(now_ts)
    log(f"звонков за период: {len(calls)}")
    if MODE == "diag":
        run_diag(calls)
        return

    state = load_state()
    finish_pending(state, now_ts)
    notes_cache = {}
    done, skipped, errors = 0, 0, []
    for call in calls:
        call_id = call.get("id")
        if str(call_id) in state:
            continue
        params = call.get("params") or {}
        duration = int(params.get("duration") or 0)
        if duration < MIN_DUR_SEC or not params.get("link"):
            state[str(call_id)] = now_ts
            skipped += 1
            continue
        lead_id = call.get("entity_id")
        if lead_id not in notes_cache:
            try:
                notes_cache[lead_id] = lead_notes(lead_id)
            except Exception as exc:
                errors.append({"call": call_id, "error": str(exc)[:250]})
                continue
        lead_calls = [note for note in notes_cache[lead_id] if note.get("note_type") in ("call_in", "call_out")]
        if call_id in covered_call_ids(lead_calls, notes_cache[lead_id]):
            state[str(call_id)] = now_ts
            skipped += 1
            continue
        try:
            job = start_recognition(download_recording(params["link"]))
            try:
                turns, audio_format, channels = finish_recognition(job)
            except TimeoutError:
                store_pending(state, call_id, call, lead_id, job, now_ts)
                log(f"  звонок {call_id}: STT не завершился за {POLL_TIMEOUT}с — перепроверим в следующем прогоне")
                done += 1
                if done >= MAX_CALLS_PER_RUN:
                    break
                continue
            text = build_note(call, turns, channels)
            if not turns or len(clean_text(text)) < 60:
                log(f"  звонок {call_id}: текста мало, заметку не создаю")
                state[str(call_id)] = now_ts
                skipped += 1
                continue
            if MODE == "live":
                amo("POST", f"/api/v4/leads/{lead_id}/notes", [{"note_type": "common", "params": {"text": text}}])
                log(f"  звонок {call_id} → сделка {lead_id}: записано {len(turns)} реплик ({audio_format}, {channels} кан.)")
            else:
                log(f"  звонок {call_id} → сделка {lead_id}: [shadow] {len(turns)} реплик; {clean_text(text)[:180]!r}")
            state[str(call_id)] = now_ts
            done += 1
            if done >= MAX_CALLS_PER_RUN:
                break
        except EmptyRecording as exc:
            if (now_ts - (call.get("created_at") or 0)) / 3600 > 12:
                state[str(call_id)] = now_ts
                skipped += 1
            else:
                errors.append({"call": call_id, "error": f"запись не готова: {exc}"})
        except Exception as exc:
            errors.append({"call": call_id, "error": str(exc)[:250]})
            log(f"  звонок {call_id}: ОШИБКА {str(exc)[:200]}")

    save_state(state)
    summary = {"mode": MODE, "calls": len(calls), "transcribed": done, "skipped": skipped,
               "errors": len(errors), "error_details": errors}
    log(f"=== Итог: обработано {done}, пропущено {skipped}, ошибок {len(errors)} ===")
    print("SUMMARY_JSON:" + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    run()
