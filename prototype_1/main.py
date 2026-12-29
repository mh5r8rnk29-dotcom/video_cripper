import argparse
import hashlib
import re
import sqlite3
import sys
from pathlib import Path

import clipper
import database
import search
import transcriber

BASE_DIR = Path(__file__).resolve().parent
INPUT_DIR = BASE_DIR / "input_videos"
OUTPUT_DIR = BASE_DIR / "output_clips"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
WINDOWS_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", re.I)


def get_videos_hash():
    videos = []
    INPUT_DIR.mkdir(exist_ok=True)

    for file in sorted(INPUT_DIR.iterdir()):
        if file.is_file() and file.suffix.lower() in VIDEO_EXTENSIONS:
            with file.open("rb") as f:
                file_hash = hashlib.file_digest(f, "sha256").hexdigest()

            videos.append((file, file_hash))
    return videos


def register_video_hash(file, file_hash):
    if database.is_registered(file_hash):
        print("登録済み:", file.name)
    else:
        database.register_video(
            file.name,
            str(file.resolve()),
            file_hash
        )
        print("新規登録:", file.name)


def analyze_videos():
    database.init_db()
    failed = False
    for file, file_hash in get_videos_hash():
        register_video_hash(file, file_hash)

        video_id = database.get_video_id(file_hash)

        if database.get_status(video_id) == "completed":
            print("解析済み:", file.name)
            continue

        # 解析開始
        database.update_status(video_id, "processing")
        try:
            transcripts = transcriber.transcribe(file)

            database.save_transcripts(video_id, transcripts)
            print("解析完了:", file.name)

        except Exception as e:
            failed = True
            database.update_status(video_id, "failed")
            print("解析失敗:", file.name, e, file=sys.stderr)
    return 1 if failed else 0


def clip_filenames(segments):
    """検索語や表示順に左右されないよう、IDの小さい順に名前を割り当てる。"""
    names = {}
    used = set()
    for segment in sorted(segments, key=lambda s: s.segment_id):
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", segment.text.strip())
        stem = stem[:70].rstrip(" .") or f"clip_{segment.segment_id}"
        if WINDOWS_DEVICE.fullmatch(stem.split(".", 1)[0].rstrip()):
            stem = "_" + stem

        name = stem
        if name.casefold() in used:
            name = f"{stem}_{segment.segment_id}"
            while name.casefold() in used:
                name += "_"
        used.add(name.casefold())
        names[segment.segment_id] = f"{name}.mp4"
    return names


def find_clips(phrase, *, list_only=False, segment_id=None):
    if phrase is None and list_only:
        results = search.list_phrases()
    else:
        results = search.search_phrase(phrase)
    if segment_id is not None:
        results = [r for r in results if r.segment_id == segment_id]

    title = "フレーズ一覧" if list_only else "検索結果"
    print(f"{title} {len(results)} 件")
    if results and not list_only:
        # 別の検索語や --segment-id で絞り込んでも同じファイル名を使う。
        filenames = clip_filenames(search.list_phrases())
    failed = False
    current_video = None
    for result in results:
        if result.video_path != current_video:
            current_video = result.video_path
            print(f"動画  {current_video}")
        print(
            f"[ID {result.segment_id}] {result.start_time:.3f} ～ "
            f"{result.end_time:.3f} 秒  {result.text}"
        )
        if list_only:
            continue

        output_path = OUTPUT_DIR / filenames[result.segment_id]
        if output_path.is_file():
            print(f"  作成済みのためスキップ  {output_path}")
            continue
        try:
            clipper.export_clip(
                result.video_path, result.start_time, result.end_time, output_path
            )
            print(f"  出力先 {output_path}")
        except Exception as exc:
            failed = True
            print(f"  ID {result.segment_id} の出力失敗  {exc}", file=sys.stderr)
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description="動画の文字起こし・検索・切り抜き")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("analyze", help="入力動画を解析（引数なしでも実行）")
    search_parser = commands.add_parser(
        "search", aliases=["clip"], help="フレーズを検索してMP4を作成（--list で一覧のみ）"
    )
    search_parser.add_argument("phrase", nargs="?", help="検索するフレーズ")
    search_parser.add_argument(
        "-l", "--list", "--list-phrases", dest="list_only", action="store_true",
        help="MP4を作らず一覧を表示。検索語を省略すると全フレーズを表示",
    )
    search_parser.add_argument("--segment-id", type=int, help="指定したIDに絞り込む")
    args = parser.parse_args()

    if args.command in (None, "analyze"):
        return analyze_videos()

    if args.phrase is None and not args.list_only:
        search_parser.error("検索語を指定してください。フレーズ一覧は --list で表示できます。")

    try:
        return find_clips(args.phrase, list_only=args.list_only, segment_id=args.segment_id)
    except ValueError as exc:
        parser.error(str(exc))
    except sqlite3.Error as exc:
        parser.error(f"DBを検索できません。先に python main.py analyze を実行してください。{exc}")


if __name__ == "__main__":
    sys.exit(main())
