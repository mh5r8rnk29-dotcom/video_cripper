from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

PADDING_SECONDS = 0.2


def export_clip(
    video_path: Path, start_time: float, end_time: float, output_path: Path
) -> Path:
    """指定区間の前後に余白を付けてMP4に書き出す。既存ファイルは上書きしない。"""
    if not (0 <= start_time < end_time and isfinite(end_time)):
        raise ValueError(f"切り抜き区間が不正です（{start_time} ～ {end_time} 秒）。")
    if not video_path.is_file():
        raise FileNotFoundError(f"元動画が見つかりません。{video_path}")
    if output_path.exists():
        raise FileExistsError(f"出力先が既に存在します。{output_path}")

    from moviepy import VideoFileClip

    output_path.parent.mkdir(parents=True, exist_ok=True)
    # 変換中の映像と一時音声は作業用フォルダに置き、成功時だけ移動する。
    with TemporaryDirectory(dir=output_path.parent) as work_dir:
        temp_path = Path(work_dir) / "clip.mp4"
        with VideoFileClip(str(video_path)) as video:
            if start_time >= video.duration:
                raise ValueError("開始時刻が動画の長さを超えています。")
            clip_start = max(0.0, start_time - PADDING_SECONDS)
            clip_end = min(video.duration, end_time + PADDING_SECONDS)
            clip = video.subclipped(clip_start, clip_end)
            clip.write_videofile(
                str(temp_path),
                codec="libx264",
                audio_codec="aac",
                temp_audiofile_path=work_dir,
                logger=None,
            )
        temp_path.rename(output_path)
    return output_path
