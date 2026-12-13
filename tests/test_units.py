"""Small pure-logic tests that don't need ffmpeg."""
from __future__ import annotations

import json
import os

from quickcut.command import _atempo, output_frame
from quickcut.models import Clip, MediaInfo
from quickcut.presets import PLATFORM_PRESETS, RESET, preset_state
from quickcut.project import apply_clip_fields, load_project, save_project
from quickcut.updates import is_newer, parse_version


def _info(path="x.mp4", w=1920, h=1080):
    return MediaInfo(path, 10, w, h, "30", 30, True, "h264", 0)


def test_version_compare():
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("1.0.0") == parse_version("1.0")
    assert not is_newer("1.0.0", "1.0")
    assert is_newer("v0.10.0", "0.9.9") and not is_newer("v0.2.0", "0.2.0")


def test_atempo_chain_multiplies_back():
    for speed in (0.25, 0.5, 0.75, 1.5, 3.0, 4.0):
        product = 1.0
        for f in _atempo(speed):
            assert 0.5 <= f <= 2.0
            product *= f
        assert abs(product - speed) < 1e-9


def test_layer_bool_fields_are_parsed_strictly(tmp_path):
    from quickcut.project import layer_from_dict
    assert layer_from_dict({"hidden": "false"}, tmp_path).hidden is False
    assert layer_from_dict({"hidden": 1}, tmp_path).hidden is False
    assert layer_from_dict({"hidden": True}, tmp_path).hidden is True


def test_music_fade_follows_the_music_end_when_not_looping():
    from quickcut.command import build_filtergraph
    from quickcut.models import ExportSettings
    clips = [Clip(_info())]   # 10 s
    def graph(**kw):
        s = ExportSettings(music="m.mp3", **kw)
        return build_filtergraph(clips, s, 1920, 1080, "30", music_input=1)
    short = graph(music_loop=False, music_length=4.0)
    assert "afade=t=out:st=3.000:d=1.000" in short
    assert "afade=t=out:st=8.000" not in short
    # Looping music, music longer than the edit, or unknown length: fade at the end of the edit.
    assert "afade=t=out:st=8.000:d=2.000" in graph(music_loop=True, music_length=4.0)
    assert "afade=t=out:st=8.000:d=2.000" in graph(music_loop=False, music_length=30.0)
    assert "afade=t=out:st=8.000:d=2.000" in graph(music_loop=False)


def test_rotation_swaps_output_frame():
    from quickcut.models import ExportSettings
    clip = Clip(_info(), rotate=90)
    assert output_frame([clip], ExportSettings()) == (1080, 1920)
    assert output_frame([clip], ExportSettings(height=720)) == (720, 1280)


def test_presets_only_use_known_fields():
    keys = set(RESET)
    for p in PLATFORM_PRESETS.values():
        keys |= set(p)
    known = {"format", "codec", "mode", "size_mb", "fps", "preset", "audio_bitrate", "aspect", "fit",
             "resolution", "auto_res"}
    assert keys <= known
    assert preset_state("Discord (10 MB)")["size_mb"] == 10.0


def test_project_relative_paths(tmp_path):
    video = tmp_path / "media" / "clip.mp4"
    video.parent.mkdir()
    video.write_bytes(b"")
    clip = Clip(_info(str(video)), start=1, end=5, speed=2.0, rotate=270, reverse=True, volume=1.5, muted=True)
    proj = tmp_path / "p.qcut"
    save_project(str(proj), [clip], {"aspect": "9:16"})
    data = json.loads(proj.read_text())
    assert data["clips"][0]["relative"] == os.path.join("media", "clip.mp4")

    # Moving the whole folder keeps the project working through the relative path.
    moved = tmp_path.parent / (tmp_path.name + "_moved")
    tmp_path.rename(moved)
    entries, export = load_project(str(moved / "p.qcut"))
    assert not entries[0]["missing"] and entries[0]["path"] == str(moved / "media" / "clip.mp4")
    assert export == {"aspect": "9:16"}
    fresh = Clip(_info(entries[0]["path"]))
    apply_clip_fields(fresh, entries[0])
    assert (fresh.start, fresh.end, fresh.speed, fresh.rotate, fresh.reverse) == (1, 5, 2.0, 270, True)
    assert (fresh.volume, fresh.muted) == (1.5, True)

    # A copy of the folder uses its own media, even though the originals are still there.
    import shutil
    save_project(str(moved / "p.qcut"), [Clip(_info(str(moved / "media" / "clip.mp4")))], {})
    copy = moved.parent / (moved.name + "_copy")
    shutil.copytree(moved, copy)
    entries, _ = load_project(str(copy / "p.qcut"))
    assert entries[0]["path"] == str(copy / "media" / "clip.mp4")
    # When only the original is left, that's used.
    (copy / "media" / "clip.mp4").unlink()
    entries, _ = load_project(str(copy / "p.qcut"))
    assert not entries[0]["missing"] and entries[0]["path"] == str(moved / "media" / "clip.mp4")

    # Projects saved before per-clip volume existed load with the defaults.
    old = {k: v for k, v in entries[0].items() if k not in ("volume", "muted")}
    older = Clip(_info(entries[0]["path"]))
    apply_clip_fields(older, old)
    assert (older.volume, older.muted) == (1.0, False)


def _spans(parts):
    return [(round(p.start, 3), round(p.end, 3)) for p in parts]


def test_split_into_even_parts():
    from quickcut.command import split_into_parts
    parts = split_into_parts(Clip(MediaInfo("x.mp4", 20, 1920, 1080, "30", 30, True, "h264", 0)), 5)
    assert _spans(parts) == [(0, 5), (5, 10), (10, 15), (15, 20)]


def test_split_with_start_time_and_leftover():
    from quickcut.command import split_into_parts
    clip = Clip(MediaInfo("x.mp4", 30, 1920, 1080, "30", 30, True, "h264", 0))
    parts = split_into_parts(clip, 7, start=10)
    assert _spans(parts) == [(10, 17), (17, 24), (24, 30)]
    assert [round(p.out_length, 3) for p in parts] == [7, 7, 6]


def test_split_max_parts_and_edge_cases():
    from quickcut.command import split_into_parts
    clip = Clip(MediaInfo("x.mp4", 30, 1920, 1080, "30", 30, True, "h264", 0))
    assert _spans(split_into_parts(clip, 7, start=10, max_parts=2)) == [(10, 17), (17, 24)]
    assert split_into_parts(clip, 5, start=30) == []
    # A leftover under 0.1 s joins the last part instead of being its own file.
    assert _spans(split_into_parts(clip, 9.98)) == [(0, 9.98), (9.98, 19.96), (19.96, 30)]
    # A clip shorter than one part comes out whole.
    assert _spans(split_into_parts(clip, 60)) == [(0, 30)]


def test_split_respects_trim_speed_and_reverse():
    from quickcut.command import split_into_parts
    info = MediaInfo("x.mp4", 30, 1920, 1080, "30", 30, True, "h264", 0)
    # Trimmed to 10-20; times count from the trim start.
    assert _spans(split_into_parts(Clip(info, start=10, end=20), 4, start=1)) == [(11, 15), (15, 19), (19, 20)]
    # At 2x, a 5 s part covers 10 s of source.
    fast = split_into_parts(Clip(info, speed=2.0), 5)
    assert _spans(fast) == [(0, 10), (10, 20), (20, 30)]
    assert all(abs(p.out_length - 5) < 1e-9 for p in fast)
    # Reversed clips play from the end, so the first part is the end of the source.
    assert _spans(split_into_parts(Clip(info, reverse=True), 10)) == [(20, 30), (10, 20), (0, 10)]


def test_part_file_names():
    from quickcut.split_dialog import part_filename, part_time
    assert part_time(10) == "00m10.0s" and part_time(59.96) == "01m00.0s"
    assert part_time(3725.5) == "1h02m05.5s"
    info = MediaInfo("x.mp4", 30, 1920, 1080, "30", 30, True, "h264", 0)
    assert part_filename("clip", 3, 120, Clip(info, start=24, end=30), ".mp4") == "clip_003_00m24.0s-00m30.0s.mp4"


# -- framing and layers -------------------------------------------------------------------------

def test_framing_fill_fit_and_pan_limits():
    from quickcut.framing import clamp_pan, crop_plan, fit_zoom, placement
    # 16:9 clip in a 9:16 frame: fill crops the sides, fit leaves bars above and below.
    p = placement(1920, 1080, 1080, 1920, 1.0)
    assert round(p.height) == 1920 and p.width > 1080 and abs(p.left + p.width / 2 - 540) < 1e-6
    z = fit_zoom(1920, 1080, 1080, 1920)
    p = placement(1920, 1080, 1080, 1920, z)
    assert round(p.width) == 1080 and round(p.height) == 608
    # Pushing it left stops with its right edge on the frame's, so no gap opens.
    px, py = clamp_pan(1920, 1080, 1080, 1920, 1.0, -5.0, 0.5)
    p = placement(1920, 1080, 1080, 1920, 1.0, px, py)
    assert abs(p.left + p.width - 1080) < 1e-6
    # ...and pushing it right shows its left edge, which crops the source from x = 0.
    cp = crop_plan(1920, 1080, 1080, 1920, 1.0, 5.0, 0.5)
    assert cp.covers and cp.crop[2] == 0 and (cp.width, cp.height) == (1080, 1920)
    # Zoomed out to fit: the whole source, padded top and bottom.
    cp = crop_plan(1920, 1080, 1080, 1920, z)
    assert not cp.covers and cp.crop is None and cp.width == 1080
    assert abs(cp.y - (1920 - cp.height) / 2) <= 1
    # Smaller than the frame: stays inside it whichever way it's pushed.
    cp = crop_plan(1280, 720, 1280, 720, 0.5, 2.0, 2.0)
    assert (cp.x + cp.width, cp.y + cp.height) == (1280, 720)


def test_clip_zoom_follows_fill_setting_until_set():
    from quickcut.framing import clip_zoom
    assert clip_zoom(None, "crop", 1920, 1080, 1080, 1920) == 1.0
    assert clip_zoom(None, "pad", 1920, 1080, 1080, 1920) < 0.5
    assert clip_zoom(1.7, "pad", 1920, 1080, 1080, 1920) == 1.7
    assert clip_zoom(99, "pad", 1920, 1080, 1080, 1920) == 4.0


def test_filter_graph_uses_clip_framing():
    from quickcut.command import build_filtergraph
    from quickcut.models import ExportSettings
    s = ExportSettings(aspect="9:16", fit="pad", height=1080)
    plain = build_filtergraph([Clip(_info())], s, 1080, 1920, "30", audio=False)
    assert "pad=1080:1920" in plain and "crop=" not in plain
    zoomed = build_filtergraph([Clip(_info(), zoom=1.0, pan_x=5.0)], s, 1080, 1920, "30", audio=False)
    assert "crop=iw*0.316667:ih*1.000000:iw*0.000000:ih*0.000000" in zoomed and "pad=1080" not in zoomed
    blur = build_filtergraph([Clip(_info())], ExportSettings(aspect="9:16", fit="blur"), 1080, 1920, "30",
                             audio=False)
    assert "boxblur" in blur and "overlay=0:656" in blur


def test_project_keeps_framing_and_layers(tmp_path):
    from quickcut.models import Layer
    from quickcut.project import load_layers
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"")
    logo = tmp_path / "art" / "logo.png"
    logo.parent.mkdir()
    logo.write_bytes(b"")
    clip = Clip(_info(str(video)), zoom=1.5, pan_x=0.2, pan_y=0.7)
    layers = [Layer("text", text="Hi", x=0.3, y=0.4, size=9, start=1, duration=2, hidden=True),
              Layer("image", image=str(logo), size=20, opacity=0.5)]
    proj = tmp_path / "p.qcut"
    save_project(str(proj), [clip], {}, layers=layers)
    entries, _ = load_project(str(proj))
    fresh = Clip(_info(str(video)))
    apply_clip_fields(fresh, entries[0])
    assert (fresh.zoom, fresh.pan_x, fresh.pan_y) == (1.5, 0.2, 0.7)
    loaded = load_layers(str(proj))
    assert loaded == layers and loaded[0].end == 3
    # A clip that was never framed stays on the Fill setting.
    save_project(str(proj), [Clip(_info(str(video)))], {})
    unframed = Clip(_info(str(video)))
    apply_clip_fields(unframed, load_project(str(proj))[0][0])
    assert unframed.zoom is None


def test_old_projects_turn_text_and_logo_into_layers(tmp_path):
    from quickcut.overlays import layers_from_old_settings
    from quickcut.project import load_layers
    proj = tmp_path / "old.qcut"
    proj.write_text(json.dumps({"app": "QuickCut", "format": 1, "clips": [], "export": {}}))
    assert load_layers(str(proj)) is None
    layers = layers_from_old_settings({"text": "Title", "text_pos": "top", "text_size": 8, "text_start": 1,
                                       "text_duration": 0, "logo": "x.png", "logo_pos": "bottom-right",
                                       "logo_size": 15, "logo_opacity": 85})
    assert [layer.kind for layer in layers] == ["image", "text"]   # text stays on top, like before
    assert layers[1].y < 0.5 and layers[1].size == 8 and layers[1].end is None
    assert layers[0].x > 0.5 and abs(layers[0].opacity - 0.85) < 1e-9
    assert layers_from_old_settings({"text": "  ", "logo": ""}) == []


def test_media_cache_job_that_raises_still_finishes():
    from quickcut.media_cache import _Job
    results = []
    _Job(lambda: 1 / 0, results.append).run()
    assert len(results) == 1 and results[0].isNull()


def test_split_into_parts_respects_min_source_length():
    from quickcut.command import build_plan, split_into_parts
    from quickcut.models import ExportSettings
    # 0.25x speed: out_length = 40s; starting at 39.85s would leave 0.15s out / 0.0375s source (< 0.05s)
    clip = Clip(_info(), speed=0.25)
    assert split_into_parts(clip, 10.0, start=39.85) == []
    # Even when a small leftover exists, every produced part must be >= 0.05s source length.
    parts = split_into_parts(clip, 10.0, start=39.7)
    assert parts and all(p.length >= 0.05 for p in parts)
    build_plan("ffmpeg", [parts[-1]], ExportSettings(output="out.mp4"))
    # At 4x speed on a 0.2s clip (out_length = 0.05s), start=0 still yields 1 whole part.
    short_fast = Clip(MediaInfo("x.mp4", 0.2, 1920, 1080, "30", 30, True, "h264", 0), speed=4.0)
    assert _spans(split_into_parts(short_fast, 5.0, start=0.0)) == [(0.0, 0.2)]


def test_apply_clip_fields_sanitizes_invalid_values():
    clip = Clip(_info())
    apply_clip_fields(clip, {"speed": 0, "zoom": True, "end": -5, "start": None, "rotate": 95, "volume": -2})
    assert clip.speed == 0.25
    assert clip.zoom is None
    assert clip.end == 0.1
    assert clip.start == 0.0
    assert clip.rotate == 90
    assert clip.volume == 0.0
    assert clip.out_length > 0


def test_project_music_relative_path(tmp_path):
    video = tmp_path / "media" / "clip.mp4"
    music = tmp_path / "media" / "song.mp3"
    video.parent.mkdir()
    video.write_bytes(b"")
    music.write_bytes(b"")
    proj = tmp_path / "p.qcut"
    save_project(str(proj), [Clip(_info(str(video)))], {"music": str(music)})
    moved = tmp_path.parent / (tmp_path.name + "_music_moved")
    tmp_path.rename(moved)
    _entries, export = load_project(str(moved / "p.qcut"))
    assert export["music"] == str(moved / "media" / "song.mp3")
    assert "music_relative" not in export


def test_copy_mode_validation_and_hevc_tag():
    from quickcut.command import build_plan, copy_mode_problems
    from quickcut.models import ExportSettings
    prores = Clip(MediaInfo("x.mov", 5, 1920, 1080, "30", 30, True, "prores", 0, audio_codec="pcm_s16le"))
    errors, _ = copy_mode_problems([prores], ExportSettings(output="out.mp4", mode="copy"))
    assert len(errors) >= 2
    aac_clip = Clip(MediaInfo("a.mp4", 5, 1920, 1080, "30", 30, True, "h264", 0, audio_codec="aac"))
    mp3_clip = Clip(MediaInfo("b.mp4", 5, 1920, 1080, "30", 30, True, "h264", 0, audio_codec="mp3"))
    errors, _ = copy_mode_problems([aac_clip, mp3_clip], ExportSettings(output="out.mp4", mode="copy"))
    assert any("audio codecs" in e for e in errors)
    hevc1 = Clip(MediaInfo("h1.mp4", 5, 1920, 1080, "30", 30, True, "hevc", 0, audio_codec="aac"))
    hevc2 = Clip(MediaInfo("h2.mp4", 5, 1920, 1080, "30", 30, True, "hevc", 0, audio_codec="aac"))
    plan = build_plan("ffmpeg", [hevc1, hevc2], ExportSettings(output="out.mp4", mode="copy"))
    assert "-tag:v" in plan.passes[-1] and "hvc1" in plan.passes[-1]


def test_build_plan_audio_hwaccel_fade_clamp_and_out_of_range_overlays():
    from quickcut.command import build_filtergraph, build_plan
    from quickcut.models import ExportSettings, Overlay
    clip = Clip(_info())
    audio_plan = build_plan("ffmpeg", [clip], ExportSettings(output="out.mp3", hw_decode=True))
    assert "-hwaccel" not in audio_plan.passes[0]
    fg = build_filtergraph([clip], ExportSettings(fade_out=25.0), 1920, 1080, "30")
    assert "fade=t=out:st=0.000:d=10.000" in fg
    assert "afade=t=out:st=0.000:d=10.000" in fg
    ov_plan = build_plan("ffmpeg", [clip], ExportSettings(
        output="out.mp4",
        overlays=[Overlay("later.png", start=20.0, end=25.0), Overlay("before.png", start=0.0, end=0.0)],
    ))
    assert "later.png" not in ov_plan.passes[-1] and "before.png" not in ov_plan.passes[-1]
