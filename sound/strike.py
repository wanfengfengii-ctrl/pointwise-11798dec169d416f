from dataclasses import dataclass

from session.lifecycle import require_active_session
from sound.output import SoundOutcome, append_output_event, get_committed_result, save_committed_result
from sound.solo import SOLO_UNAVAILABLE, settle_press
from sound.tuning import effective_transposition
from sound.voices import (
    Voice, active_voices, add_voice, delete_voice, has_active_source,
    set_one_voice_muted, sounding_pitches,
)


@dataclass(frozen=True)
class PressIntent:
    session_id: str
    request_id: str
    keyboard_id: str
    key: int
    foreground: bool = False


def commit_strike(connection, intent):
    prior = get_committed_result(connection, intent.session_id, intent.request_id)
    if prior is not None:
        prior.require_intent(intent.keyboard_id, 'press', key=intent.key, foreground=intent.foreground)
        return prior
    session = require_active_session(connection, intent.session_id)
    shift = effective_transposition(connection, intent.session_id, intent.keyboard_id)
    pitch = intent.key + shift

    if not session.solo_enabled:
        already_sounding = has_active_source(connection, intent.session_id, pitch)
        add_voice(connection, Voice(intent.session_id, intent.request_id, intent.keyboard_id, pitch))
        if not already_sounding:
            append_output_event(connection, intent.session_id, 'start', pitch, intent.request_id)
        outcome = SoundOutcome(intent.session_id, intent.request_id, intent.keyboard_id, 'press',
                               key=intent.key, pitch=pitch)
        return save_committed_result(connection, outcome)

    already_sounding = pitch in sounding_pitches(connection, intent.session_id)
    had_source = any(
        voice.pitch == pitch for voice in active_voices(connection, intent.session_id)
    )
    # Pre-insert as muted so capacity planning sees the full source set without
    # granting the new voice a sounding slot; the final flag is written below.
    add_voice(connection, Voice(intent.session_id, intent.request_id, intent.keyboard_id, pitch,
                                muted=True, foreground=intent.foreground))
    muted_after = settle_press(connection, session, intent.request_id)
    if muted_after is None:
        delete_voice(connection, intent.session_id, intent.request_id)
        outcome = SoundOutcome(intent.session_id, intent.request_id, intent.keyboard_id, 'press',
                               key=intent.key, error=SOLO_UNAVAILABLE, foreground=intent.foreground)
        return save_committed_result(connection, outcome)
    set_one_voice_muted(connection, intent.session_id, intent.request_id, pitch in muted_after)
    # Only a brand new pitch that ends up sounding needs its own start event;
    # changes to an existing pitch's muted state are emitted by settle_press.
    if not had_source and not already_sounding and pitch not in muted_after:
        append_output_event(connection, intent.session_id, 'start', pitch, intent.request_id)
    outcome = SoundOutcome(intent.session_id, intent.request_id, intent.keyboard_id, 'press',
                           key=intent.key, pitch=pitch, foreground=intent.foreground)
    return save_committed_result(connection, outcome)
