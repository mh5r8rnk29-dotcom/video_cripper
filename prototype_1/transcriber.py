from functools import cache


@cache
def get_model():
    # 検索や解析済み動画のスキップ時には、モデルを読み込まない。
    from faster_whisper import WhisperModel

    return WhisperModel("small", device="cpu", compute_type="int8")


def transcribe(file_path):
    segments, _ = get_model().transcribe(
        str(file_path),
        language="ja",
        vad_filter=True
    )

    transcripts = []

    for segment in segments:
        transcripts.append({
            "start": segment.start,
            "end": segment.end,
            "text": segment.text
        })

    return transcripts
