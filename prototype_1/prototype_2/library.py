"""ブラウザとPrototype 1の間で、IDをファイルや区間に変換する。"""
import io
import re
import shutil
import threading
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import clipper
import database
import main
import search


@lru_cache(maxsize=1)
def _catalog(db_path, mtime):
    rows = search.list_phrases()
    return {s.segment_id: s for s in rows}, main.clip_filenames(rows)


def catalog():
    db = database.DB_PATH
    if not db.exists():
        return {}, {}
    return _catalog(db, db.stat().st_mtime_ns)


def library(phrase=""):
    rows, names = catalog()
    matches = search.search_phrase(phrase) if phrase and rows else rows.values()
    files = {p.name for p in main.OUTPUT_DIR.glob("*.mp4") if p.is_file()}
    return {
        "padding": clipper.PADDING_SECONDS,
        "items": [
            {"id": s.segment_id, "source": s.video_path.name, "text": s.text,
             "start": s.start_time, "end": s.end_time, "name": names[s.segment_id],
             "saved": names[s.segment_id] in files}
            for s in matches
        ],
    }


def resolve(segment_id, saved=False):
    rows, names = catalog()
    if segment_id not in rows:
        raise FileNotFoundError("フレーズが見つかりません。")
    row = rows[segment_id]
    folder = main.OUTPUT_DIR if saved else main.INPUT_DIR
    path = folder / names[segment_id] if saved else row.video_path
    if path.resolve().parent != folder.resolve() or path.suffix.lower() not in main.VIDEO_EXTENSIONS:
        raise FileNotFoundError("動画フォルダ内のファイルのみ使用できます。")
    return row, path


def media_info(segment_id):
    row, path = resolve(segment_id)
    if not path.is_file():
        raise FileNotFoundError("元動画を input_videos に戻してください。")
    return path, path.stat().st_mtime_ns, row.start_time, row.end_time


@lru_cache(maxsize=300)
def thumbnail(path, mtime, start, end, large=False):
    import av

    # 先頭の暗転を避け、発話中のフレームを取得する。
    target = start + min((end - start) / 2, 0.65)
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        container.seek(int(target / stream.time_base), stream=stream)
        frame = None
        for frame in container.decode(stream):
            if frame.time is not None and frame.time >= target:
                break
        if frame is None:
            raise ValueError("サムネイルを取得できません。")
        width = min(frame.width, 960 if large else 240)
        height = max(1, round(width * frame.height / frame.width))
        image = frame.reformat(width=width, height=height, format="rgb24").to_image()
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=85)
        return buf.getvalue()


@lru_cache(maxsize=128)
def waveform(path, mtime, start, end):
    """前後の余白を含む区間を等分し、音量のピークを返す。"""
    import av
    import numpy as np

    start = max(0, start - clipper.PADDING_SECONDS)
    end += clipper.PADDING_SECONDS
    peaks = np.zeros(140)
    with av.open(str(path)) as container:
        if container.duration:
            end = min(end, container.duration / av.time_base)
        if container.streams.audio and end > start:
            stream = container.streams.audio[0]
            container.seek(int(start / stream.time_base), stream=stream)
            for frame in container.decode(stream):
                if frame.time is None:
                    continue
                if frame.time >= end:
                    break
                data = np.abs(frame.to_ndarray().astype(float)).max(axis=0)
                times = frame.time + np.arange(data.size) * (frame.samples / frame.sample_rate / data.size)
                bins = np.floor((times - start) * len(peaks) / (end - start)).astype(int)
                mask = (bins >= 0) & (bins < len(peaks))
                np.maximum.at(peaks, bins[mask], data[mask])
    if peaks.max():
        peaks = np.sqrt(peaks / peaks.max())
    return {"start": start, "end": end, "peaks": peaks.round(3).tolist()}


def import_video(filename, stream, size):
    if (not filename or Path(filename).name != filename or Path(filename).suffix.lower()
            not in main.VIDEO_EXTENSIONS or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)
            or main.WINDOWS_DEVICE.fullmatch(filename.split(".")[0].rstrip())):
        raise ValueError("対応する動画ファイルを選択してください。")
    if size <= 0:
        raise ValueError("空のファイルは追加できません。")
    main.INPUT_DIR.mkdir(exist_ok=True)
    dest = main.INPUT_DIR / filename
    if dest.exists():
        raise FileExistsError("同名の動画があります。登録済みの場合は「入力フォルダを解析」を使ってください。")
    with TemporaryDirectory(dir=main.INPUT_DIR) as tmp:
        staged = Path(tmp) / "upload"
        with staged.open("wb") as out:
            while size:
                data = stream.read(min(1024 * 1024, size))
                if not data:
                    raise ValueError("動画の転送が中断されました。")
                out.write(data)
                size -= len(data)
        # 排他的に新規作成し、同名の元動画を上書きしない。
        dest.hardlink_to(staged)


class Jobs:
    """一度に1ジョブだけ実行し、HTTPスレッドから進捗を確認できるようにする。"""
    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"running": False, "message": "", "errors": []}

    def start(self, action, ids):
        if action not in ("analyze", "export"):
            raise ValueError("不明な操作です。")
        if action == "export":
            if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
                raise ValueError("フレーズを選択してください。")
            ids = list(dict.fromkeys(ids))
            if not set(ids).issubset(catalog()[0]):
                raise ValueError("一覧を更新してください。")
        if not self.lock.acquire(blocking=False):
            raise ValueError("処理中です。完了してからお試しください。")
        self.state = {"running": True, "message": "準備中…", "errors": []}
        threading.Thread(target=self._run, args=(action, ids)).start()

    def _run(self, action, ids):
        errors = []
        message = "処理に失敗しました"
        try:
            if action == "analyze":
                self.state["message"] = "入力フォルダを解析中…"
                if main.analyze_videos():
                    errors.append("解析できない動画があります。起動したターミナルを確認してください。")
                _catalog.cache_clear()
                message = "動画の解析が完了しました"
            else:
                created = skipped = 0
                for index, key in enumerate(ids, 1):
                    self.state["message"] = f"クリップ作成中  {index} / {len(ids)}"
                    try:
                        row, source = resolve(key)
                        _, dest = resolve(key, saved=True)
                        if dest.is_file():
                            skipped += 1
                            continue
                        clipper.export_clip(source, row.start_time, row.end_time, dest)
                        created += 1
                    except Exception as exc:
                        errors.append(f"ID {key}  {exc}")
                message = f"{created}件のクリップを作成しました"
                if skipped:
                    message += f"（作成済み {skipped}件）"
        except Exception as exc:
            errors.append(str(exc))
        finally:
            self.state = {"running": False, "message": message, "errors": errors}
            self.lock.release()
