import mido

from fl_studio_mcp.music import midi_export


def test_build_midi_emits_tempo_track_and_ordered_clamped_notes():
    midi = midi_export.build_midi(
        [
            {
                "name": "A" * 45,
                "channel": 17,
                "notes": [
                    {"pitch": -2, "start_bars": 0, "length_bars": 0.25, "velocity": 0},
                    {"pitch": 130, "start_bars": 0.25, "length_bars": 0.25, "velocity": 1.6},
                ],
            }
        ],
        bpm=120,
        ppq=120,
        beats_per_bar=4,
    )

    assert midi.type == 1
    assert len(midi.tracks) == 2
    conductor, notes = midi.tracks
    assert conductor[0].name == "Tempo"
    assert conductor[1].tempo == mido.bpm2tempo(120)
    assert conductor[2].numerator == 4
    assert notes[0].name == "A" * 40
    assert notes[1].type == "note_on" and notes[1].note == 0
    assert notes[1].velocity == 1 and notes[1].channel == 1
    assert notes[2].type == "note_off"
    assert notes[3].type == "note_on" and notes[3].note == 127
    assert notes[3].velocity == 2
    assert notes[2].time == 120
    assert notes[3].time == 0


def test_build_midi_handles_empty_track_and_velocity_boundaries():
    midi = midi_export.build_midi(
        [{"notes": [{"pitch": 64, "start_bars": 0, "length_bars": 0, "velocity": 200}]}],
        bpm=90,
        ppq=96,
        beats_per_bar=3,
    )

    assert len(midi.tracks) == 2
    track = midi.tracks[1]
    assert track[0].name == "Track"
    assert track[1].velocity == 127
    assert track[2].time == 1


def test_write_midi_creates_parent_and_returns_readable_file(tmp_path):
    path = tmp_path / "nested" / "song.mid"

    result = midi_export.write_midi(
        [{"name": "Lead", "notes": []}],
        bpm=100,
        path=str(path),
    )

    assert path.is_file()
    assert len(mido.MidiFile(path).tracks) == 2
    assert result.tracks[1][0].name == "Lead"


def test_write_midi_supports_a_relative_path_without_parent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    midi_export.write_midi([], bpm=120, path="empty.mid")

    assert (tmp_path / "empty.mid").is_file()
