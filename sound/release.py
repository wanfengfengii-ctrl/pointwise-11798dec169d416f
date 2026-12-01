from dataclasses import dataclass

from control.request_book import get_request
from session.lifecycle import require_active_session
from sound.output import SoundOutcome, append_output_event, get_committed_result, save_committed_result
from sound.solo import settle_release
from sound.voices import active_voices, end_voice, get_voice, has_active_source, sounding_pitches


@dataclass(frozen=True)
class ReleaseIntent:
    session_id: str
    request_id: str
    keyboard_id: str
    press_id: str


def commit_release(connection, intent):
    prior = get_committed_result(connection, intent.session_id, intent.request_id)
    if prior is not None:
        prior.require_intent(intent.keyboard_id, 'release', press_id=intent.press_id)
        return prior
    session = require_active_session(connection, intent.session_id)
    voice = get_voice(connection, intent.session_id, intent.press_id)
    if voice is None:
        source = get_request(connection, intent.session_id, intent.press_id)
        if source is None or source.status == 'pending':
            # The referenced press is still in flight: the release keeps waiting.
            return None
        # A settled press without a source (e.g. a rejected solo) can never be released.
        outcome = SoundOutcome(intent.session_id, intent.request_id, intent.keyboard_id, 'release',
                               press_id=intent.press_id, error='invalid_reference')
        return save_committed_result(connection, outcome)
    if voice.keyboard_id != intent.keyboard_id or not voice.active:
        outcome = SoundOutcome(intent.session_id, intent.request_id, intent.keyboard_id, 'release',
                               press_id=intent.press_id, error='invalid_reference')
        return save_committed_result(connection, outcome)

    was_muted = voice.muted
    end_voice(connection, voice)
    if session.solo_enabled:
        # The released pitch stops first (when it was sounding and has no
        # remaining source); rebalance then emits restoration starts after it.
        if not was_muted and voice.pitch not in sounding_pitches(connection, intent.session_id):
            append_output_event(connection, intent.session_id, 'stop', voice.pitch, intent.request_id)
        settle_release(connection, session, voice, intent.request_id)
    elif not has_active_source(connection, intent.session_id, voice.pitch):
        append_output_event(connection, intent.session_id, 'stop', voice.pitch, intent.request_id)

    outcome = SoundOutcome(intent.session_id, intent.request_id, intent.keyboard_id, 'release',
                           press_id=intent.press_id, pitch=voice.pitch)
    return save_committed_result(connection, outcome)


def silence_session(connection, session_id):
    voices = active_voices(connection, session_id)
    sounding = sounding_pitches(connection, session_id)
    for voice in voices:
        end_voice(connection, voice)
    for pitch in sounding:
        append_output_event(connection, session_id, 'stop', pitch, None)
