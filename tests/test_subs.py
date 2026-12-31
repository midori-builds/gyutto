from gyutto.core.subs import find_beside, read_text, speech_ranges

SRT = """1
00:00:01,000 --> 00:00:02,000
（ドアの音）

2
00:00:03,000 --> 00:00:04,000
♪～

3
00:00:05,000 --> 00:00:06,000
（太郎）おはよう

"""


def test_sound_descriptions_and_songs_are_ignored():
    assert speech_ranges(SRT) == [(5, 6)]


def ass(*lines):
    head = "[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    return head + "".join(
        f"Dialogue: 0,0:00:0{i}.00,0:00:0{i}.50,{style},,0,0,0,,{text}\n" for i, style, text in lines)


def test_sign_and_song_styles_are_ignored():
    text = ass((1, "Default", "hi"), (3, "Signs", "SCHOOL"), (5, "OP_romaji", "la"), (7, "Opal", "hey"))
    assert speech_ranges(text) == [(1, 1.5), (7, 7.5)]


def test_style_filter_backs_off_when_it_would_remove_everything():
    assert speech_ranges(ass((1, "Title", "hi"))) == [(1, 1.5)]


def test_japanese_encodings(tmp_path):
    f = tmp_path / "a.srt"
    for encoding in ("utf-8", "utf-8-sig", "cp932", "utf-16"):
        f.write_text(SRT.replace("～", ""), encoding=encoding)
        assert "おはよう" in read_text(f)


def test_find_beside(tmp_path):
    for name in ("ep1.mkv", "ep1.srt", "ep1.ja.ass", "ep10.srt", "ep1.txt"):
        (tmp_path / name).touch()
    assert [p.name for p in find_beside(tmp_path / "ep1.mkv")] == ["ep1.ja.ass", "ep1.srt"]
