from dataclasses import dataclass

from sound.output import read_committed_results
from sound.voices import muted_pitches, sounding_pitches


@dataclass(frozen=True)
class LiveSound:
    pitches: list[int]
    muted_pitches: list[int]
    operations: dict[str, int]


def build_live_notes(connection, session_id, solo_enabled=False):
    pitches = sounding_pitches(connection, session_id)
    muted = muted_pitches(connection, session_id) if solo_enabled else []
    operations = {
        result.request_id: result.pitch for result in read_committed_results(connection, session_id)
        if result.pitch is not None
    }
    return LiveSound(pitches, muted, operations)
