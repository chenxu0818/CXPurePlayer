"""属性报告规则回归测试：PotPlayer 参考字段集、按流分节、同字段取参考写法。"""

from app.core.info_format import clean_mediainfo_report


def _section(out: str, title: str) -> list[str]:
    lines = out.splitlines()
    i = lines.index(title)
    j = i + 1
    while j < len(lines) and lines[j].strip():
        j += 1
    return lines[i + 1:j]


def _value(lines: list[str], key: str) -> str:
    for line in lines:
        name, sep, value = line.partition(" : ")
        if sep and name.strip() == key:
            return value.strip()
    return ""


def test_streams_are_separated_and_not_merged():
    """video 与 audio 的同名字段必须各归各段，不能合并成一条。"""
    report = """General
Format : MPEG-TS

Video
ID : 256 (0x100)
Duration : 1 h 31 min 58 s
Frame rate : 25.000 FPS
Bit rate : 7 561 kb/s

Audio #1
ID : 257 (0x101)
Duration : 1 h 31 min 58 s
Frame rate : 41.667 FPS
Bit rate : 256 kb/s

Audio #2
ID : 258 (0x102)
Duration : 1 h 31 min 58 s
Frame rate : 31.250 FPS
Bit rate : 384 kb/s

Menu
00:00:00.000 : en:Chapter 01
"""
    out = clean_mediainfo_report(report)
    titles = [line for line in out.splitlines() if line and " : " not in line]
    assert titles == ["General", "Video", "Audio #1", "Audio #2", "Menu"]

    for title, expected in (
        ("Video", ("256 (0x100)", "25.000 FPS", "7 561 kb/s")),
        ("Audio #1", ("257 (0x101)", "41.667 FPS", "256 kb/s")),
        ("Audio #2", ("258 (0x102)", "31.250 FPS", "384 kb/s")),
    ):
        lines = _section(out, title)
        assert _value(lines, "ID") == expected[0]
        assert _value(lines, "Frame rate") == expected[1]
        assert _value(lines, "Bit rate") == expected[2]
        assert _value(lines, "Duration") == "1 h 31 min 58 s"

    assert "00:00:00.000 : en:Chapter 01" in out


def test_preferred_values_follow_potplayer_reference():
    """同字段多写法只留一条，贴合 PotPlayer 参考写法。"""
    report = """General
ID : 315
ID : 315 (0x13B)
File size : 3065632716
File size : 2.86 GiB
Overall bit rate mode : VBR
Overall bit rate mode : Variable
Overall bit rate : 8207977
Overall bit rate : 8 208 kb/s
Frame rate : 25.000
Frame rate : 25.000 FPS

Video
Duration : 2986824
Duration : 49 min 46 s
Duration : 00:49:46.824
Bit rate : 7091170
Bit rate : 7 091 kb/s
Maximum bit rate : 11500000
Maximum bit rate : 11.5 Mb/s
Width : 1920
Width : 1 920 pixels
Display aspect ratio : 1.778
Display aspect ratio : 16:9
Bit depth : 8
Bit depth : 8 bits
Scan type, store method : InterleavedFields
Scan type, store method : Interleaved fields
Scan order : TFF
Scan order : Top Field First
Format settings, Reference frames : 4
Format settings, Reference frames : 4 frames
Stream size : 2647523627
Stream size : 2.47 GiB (86%)

Audio #1
Channel(s) : 2
Channel(s) : 2 channels
Sampling rate : 48000
Sampling rate : 48.0 kHz
Frame rate : 41.667
Frame rate : 41.667 FPS (1152 SPF)
Delay relative to video : -482
Delay relative to video : -482 ms
"""
    out = clean_mediainfo_report(report)
    general = _section(out, "General")
    video = _section(out, "Video")
    audio = _section(out, "Audio #1")

    assert _value(general, "ID") == "315 (0x13B)"
    assert _value(general, "File size") == "2.86 GiB"
    assert _value(general, "Overall bit rate mode") == "Variable"
    assert _value(general, "Overall bit rate") == "8 208 kb/s"
    assert _value(general, "Frame rate") == "25.000 FPS"
    assert _value(video, "Duration") == "49 min 46 s"
    assert _value(video, "Bit rate") == "7 091 kb/s"
    assert _value(video, "Maximum bit rate") == "11.5 Mb/s"
    assert _value(video, "Width") == "1 920 pixels"
    assert _value(video, "Display aspect ratio") == "16:9"
    assert _value(video, "Bit depth") == "8 bits"
    assert _value(video, "Scan type, store method") == "Interleaved fields"
    assert _value(video, "Scan order") == "Top Field First"
    assert _value(video, "Format settings, Reference frames") == "4 frames"
    assert _value(video, "Stream size") == "2.47 GiB (86%)"
    assert _value(audio, "Channel(s)") == "2 channels"
    assert _value(audio, "Sampling rate") == "48.0 kHz"
    assert _value(audio, "Frame rate") == "41.667 FPS (1152 SPF)"
    assert _value(audio, "Delay relative to video") == "-482 ms"
    assert len([line for line in video if line.startswith("Duration")]) == 1


def test_noise_filtered_but_important_fields_kept():
    """内部统计字段不展示；参考没有但重要的信息保留。"""
    report = """General
Count : 351
Kind of stream : General
Video_Format_List : AVC
Format : MPEG-TS

Video
Count : 390
Stream identifier : 0
Format : AVC
Color primaries : BT.709
Frame count : 74671
Writing library : x264 core 164
Encoding settings : cabac=1

Audio #1
Language : chi
Title : Mandarin
Default : Yes
"""
    out = clean_mediainfo_report(report)
    assert "Count" not in out
    assert "Kind of stream" not in out
    assert "Video_Format_List" not in out
    assert "Stream identifier" not in out
    video = _section(out, "Video")
    assert _value(video, "Color primaries") == "BT.709"
    assert _value(video, "Frame count") == "74671"
    assert _value(video, "Writing library") == "x264 core 164"
    assert _value(video, "Encoding settings") == "cabac=1"
    audio = _section(out, "Audio #1")
    assert _value(audio, "Language") == "chi"
    assert _value(audio, "Title") == "Mandarin"
    assert _value(audio, "Default") == "Yes"
