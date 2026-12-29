import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "database.db"


@contextmanager
def connect(*, read_only=False):
    """処理ごとに接続し、成功時は確定、例外時は取り消してから閉じる。"""
    target = DB_PATH.as_uri() + "?mode=ro" if read_only else DB_PATH
    with closing(sqlite3.connect(target, uri=read_only)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn


def init_db():
    with connect() as conn:
        conn.execute("BEGIN")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS videos (
                id INTEGER PRIMARY KEY,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                file_hash TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'pending'
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS transcripts (
                id INTEGER PRIMARY KEY,
                video_id INTEGER NOT NULL,
                start_time REAL NOT NULL,
                end_time REAL NOT NULL,
                text TEXT NOT NULL,
                FOREIGN KEY (video_id) REFERENCES videos(id)
            )
        """)

        # CREATE TABLE IF NOT EXISTS では既存テーブルの列は増えない。
        columns = {row[1] for row in conn.execute("PRAGMA table_info(videos)")}
        if "status" not in columns:
            conn.execute("""
                ALTER TABLE videos ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'
            """)
            conn.execute("""
                UPDATE videos SET status = 'completed'
                WHERE id IN (SELECT video_id FROM transcripts)
            """)


def is_registered(file_hash):
    return get_video_id(file_hash) is not None


def register_video(file_name, file_path, file_hash):
    with connect() as conn:
        conn.execute("""
            INSERT INTO videos (file_name, file_path, file_hash)
            VALUES (?, ?, ?)
        """, (file_name, file_path, file_hash))


def get_video_id(file_hash):
    with connect() as conn:
        result = conn.execute("""
            SELECT id FROM videos
            WHERE file_hash = ?
        """, (file_hash,)).fetchone()

    return result[0] if result else None


def save_transcripts(video_id, transcripts):
    if video_id is None:
        raise ValueError("動画が登録されていません")

    with connect() as conn:
        conn.execute("""
            DELETE FROM transcripts WHERE video_id = ?
        """, (video_id,))

        conn.executemany("""
            INSERT INTO transcripts (
                video_id, start_time, end_time, text
            )
            VALUES (?, ?, ?, ?)
        """, [
            (
                video_id,
                segment["start"],
                segment["end"],
                segment["text"]
            )
            for segment in transcripts
        ])

        conn.execute("""
            UPDATE videos
            SET status = 'completed'
            WHERE id = ?
        """, (video_id,))


def get_status(video_id):
    with connect() as conn:
        result = conn.execute("""
            SELECT status FROM videos
            WHERE id = ?
        """, (video_id,)).fetchone()

    return result[0] if result else None


def update_status(video_id, status):
    with connect() as conn:
        conn.execute("""
            UPDATE videos
            SET status = ?
            WHERE id = ?
        """, (status, video_id))
