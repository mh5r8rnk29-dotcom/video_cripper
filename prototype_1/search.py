from dataclasses import dataclass
from pathlib import Path

import database


@dataclass(frozen=True)
class SearchResult:
    segment_id: int
    video_path: Path
    start_time: float
    end_time: float
    text: str


def search_phrase(phrase: str) -> list[SearchResult]:
    """フレーズを含むセグメントを動画ごとに時刻順で返す。時刻の単位は秒。"""
    if not phrase.strip():
        raise ValueError("空のフレーズは検索できません。")
    return _load_segments(phrase)


def list_phrases() -> list[SearchResult]:
    """解析済み動画の全セグメントを動画ごとに時刻順で返す。"""
    return _load_segments(None)


def _load_segments(phrase: str | None) -> list[SearchResult]:
    with database.connect(read_only=True) as conn:
        rows = conn.execute("""
            SELECT t.id, v.file_path, t.start_time, t.end_time, t.text
            FROM transcripts AS t
            JOIN videos AS v ON v.id = t.video_id
            WHERE v.status = 'completed'
              AND (:phrase IS NULL OR instr(t.text, :phrase) > 0)
            ORDER BY v.id, t.start_time, t.id
        """, {"phrase": phrase})
        return [
            SearchResult(segment_id, Path(path), start, end, text)
            for segment_id, path, start, end, text in rows
        ]
