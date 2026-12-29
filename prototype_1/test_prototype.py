import io
import sqlite3
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import clipper
import database
import main
import search


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        # 本物のDBや動画に触れないよう、各テストに専用の作業場所を用意する。
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(database, "DB_PATH", self.root / "test.db"))
        self.enterContext(patch.object(main, "INPUT_DIR", self.root / "input"))
        self.enterContext(patch.object(main, "OUTPUT_DIR", self.root / "output"))
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))

    def test_analysis_skips_duplicates_and_non_video_files(self):
        main.INPUT_DIR.mkdir()
        for name in ("a.MP4", "copy.mp4", "notes.txt"):
            (main.INPUT_DIR / name).write_bytes(b"same" if name != "notes.txt" else b"note")
        with patch("transcriber.transcribe", return_value=[]) as transcribe:
            self.assertEqual(main.analyze_videos(), 0)
            self.assertEqual(main.analyze_videos(), 0)
            transcribe.assert_called_once_with(main.INPUT_DIR / "a.MP4")
        self.assertEqual(database.get_status(1), "completed")

    def test_upgrade_preserves_transcripts(self):
        with database.connect() as conn:
            conn.executescript("""
                CREATE TABLE videos (
                    id INTEGER PRIMARY KEY, file_name TEXT, file_path TEXT, file_hash TEXT
                );
                CREATE TABLE transcripts (
                    id INTEGER PRIMARY KEY, video_id INTEGER, start_time REAL,
                    end_time REAL, text TEXT
                );
                INSERT INTO videos VALUES (1, 'a.mp4', 'a.mp4', 'a'), (2, 'b.mp4', 'b.mp4', 'b');
                INSERT INTO transcripts VALUES (10, 1, 0, 2, '以前のデータ');
            """)
        database.init_db()
        database.init_db()
        self.assertEqual(database.get_status(1), "completed")
        self.assertEqual(database.get_status(2), "pending")
        self.assertEqual(search.search_phrase("以前")[0].segment_id, 10)

    def test_search_never_creates_a_missing_database(self):
        with self.assertRaises(sqlite3.OperationalError):
            search.search_phrase("動画")
        self.assertFalse(database.DB_PATH.exists())

    def test_literal_search_across_videos(self):
        database.init_db()
        for name in ("a.mp4", "b.mp4", "c.mp4"):
            database.register_video(name, str(self.root / name), name)
            video_id = database.get_video_id(name)
            self.assertEqual(database.get_status(video_id), "pending")
            database.save_transcripts(video_id, [
                {"start": 5, "end": 6, "text": "待って 100%_OK"},
                {"start": 1, "end": 2.5, "text": "待ってよ"},
            ])
        database.update_status(3, "failed")
        hits = search.search_phrase("待って")
        self.assertEqual(
            [(hit.video_path.name, hit.start_time, hit.end_time) for hit in hits],
            [("a.mp4", 1, 2.5), ("a.mp4", 5, 6), ("b.mp4", 1, 2.5), ("b.mp4", 5, 6)],
        )
        self.assertEqual(len(search.search_phrase("%_")), 2)
        self.assertEqual(search.search_phrase("' OR 1=1 --"), [])
        with self.assertRaises(ValueError):
            search.search_phrase("  ")

    def test_list_all_or_matching_phrases_without_export(self):
        database.init_db()
        database.register_video("a.mp4", "a.mp4", "abc")
        database.save_transcripts(1, [
            {"start": 5, "end": 6, "text": "待ってよ"},
            {"start": 1, "end": 2, "text": "先に行くよ"},
        ])
        with patch("clipper.export_clip") as export:
            with patch("sys.argv", ["main.py", "search", "--list"]):
                self.assertEqual(main.main(), 0)
            listing = self.stdout.getvalue()
            self.assertLess(listing.index("先に行くよ"), listing.index("待ってよ"))
            with redirect_stdout(io.StringIO()) as filtered:
                with patch("sys.argv", ["main.py", "search", "待って", "--list"]):
                    self.assertEqual(main.main(), 0)
            self.assertIn("待ってよ", filtered.getvalue())
            self.assertNotIn("先に行くよ", filtered.getvalue())
            export.assert_not_called()
        self.assertFalse(main.OUTPUT_DIR.exists())

    def test_search_without_phrase_never_exports_everything(self):
        with patch("sys.argv", ["main.py", "search"]), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                main.main()
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(main.OUTPUT_DIR.exists())

    def test_search_exports_new_matches_and_skips_existing_files(self):
        database.init_db()
        database.register_video("a.mp4", "a.mp4", "abc")
        database.save_transcripts(1, [
            {"start": 0, "end": 1, "text": "待ってよ"},
            {"start": 2, "end": 3, "text": "ちょっと待って"},
            {"start": 3, "end": 4, "text": "はい"},
        ])
        main.OUTPUT_DIR.mkdir()
        existing = main.OUTPUT_DIR / "待ってよ.mp4"
        existing.write_bytes(b"original")
        with patch("sys.argv", ["main.py", "search", "待って"]), patch("clipper.export_clip") as export:
            self.assertEqual(main.main(), 0)
            export.assert_called_once_with(Path("a.mp4"), 2, 3, main.OUTPUT_DIR / "ちょっと待って.mp4")
        self.assertEqual(existing.read_bytes(), b"original")

    def test_phrase_filenames_are_safe_and_distinct(self):
        texts = ["同じ", "同じ", "a/b:?", "CON", "..", "長" * 100, "A", "a"]
        rows = [
            search.SearchResult(i, Path("a.mp4"), 0, 1, text)
            for i, text in enumerate(texts, start=1)
        ]
        names = main.clip_filenames(reversed(rows))
        self.assertEqual(names[1], "同じ.mp4")
        self.assertEqual(names[2], "同じ_2.mp4")
        self.assertEqual(names[3], "a_b__.mp4")
        self.assertEqual(names[4], "_CON.mp4")
        self.assertEqual(names[5], "clip_5.mp4")
        self.assertEqual(names[6], "長" * 70 + ".mp4")
        self.assertEqual(len({n.casefold() for n in names.values()}), len(rows))

    def test_selected_duplicate_keeps_its_id_suffix(self):
        database.init_db()
        database.register_video("a.mp4", "a.mp4", "abc")
        database.save_transcripts(1, [
            {"start": 0, "end": 1, "text": "よいしょ"},
            {"start": 2, "end": 3, "text": "よいしょ"},
        ])
        with patch("clipper.export_clip") as export:
            main.find_clips("よい", segment_id=2)
            export.assert_called_once_with(Path("a.mp4"), 2, 3, main.OUTPUT_DIR / "よいしょ_2.mp4")

    def test_clip_selected_segment_and_keep_existing_file(self):
        from moviepy import ColorClip, VideoFileClip

        source = self.root / "テスト.mp4"
        with ColorClip((64, 64), color=(0, 100, 200), duration=2) as video:
            video.write_videofile(str(source), fps=10, codec="libx264", logger=None)
        database.init_db()
        database.register_video(source.name, str(source), "abc")
        database.save_transcripts(1, [
            {"start": 0, "end": 0.5, "text": "テスト1"},
            {"start": 0.5, "end": 1.5, "text": "テスト2"},
        ])
        with patch("sys.argv", ["main.py", "clip", "テスト", "--segment-id", "2"]):
            self.assertEqual(main.main(), 0)
        output = main.OUTPUT_DIR / "テスト2.mp4"
        self.assertEqual(list(main.OUTPUT_DIR.iterdir()), [output])
        with VideoFileClip(str(output)) as result:
            self.assertAlmostEqual(result.duration, 1.4, delta=0.1)
        with self.assertRaises(FileExistsError):
            clipper.export_clip(source, 0, 1, output)

    def test_padding_stays_within_video(self):
        from moviepy import ColorClip, VideoFileClip

        source = self.root / "source.mp4"
        with ColorClip((64, 64), color=(0, 100, 200), duration=2) as video:
            video.write_videofile(str(source), fps=25, codec="libx264", logger=None)
        for start, end in [(0.1, 0.8), (1.2, 1.9)]:
            with self.subTest(start=start, end=end):
                output = self.root / f"clip_{start}.mp4"
                clipper.export_clip(source, start, end, output)
                with VideoFileClip(str(output)) as result:
                    self.assertAlmostEqual(result.duration, 1.0, delta=0.04)

    def test_invalid_times_and_missing_source(self):
        source = self.root / "missing.mp4"
        output = self.root / "out.mp4"
        for start, end in [(-1, 1), (2, 2), (3, 2)]:
            with self.assertRaises(ValueError):
                clipper.export_clip(source, start, end, output)
        with self.assertRaises(FileNotFoundError):
            clipper.export_clip(source, 0, 1, output)
        self.assertFalse(output.exists())
