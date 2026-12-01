"""Solo yielding state and the capacity settlement used by foreground presses.

A session is solo-enabled when opening supplies ``polyphony_limit`` and
``yield_keyboard_id``. Ordinary (non-foreground) sources may hold at most
``polyphony_limit`` distinct pitches, counting muted sources as still held.
A foreground source is protected from yielding; any pitch with a protected
source (a foreground voice or a voice from a keyboard other than the yield
keyboard) can never be muted. ``fixed`` keeps the first yielded pitch for the
whole solo and rejects once it becomes ineligible; ``reassign`` keeps the
recent choice while eligible and otherwise takes the lowest replacement.
"""
from sound.output import append_output_event
from sound.voices import active_voices, set_voice_muted

DEFAULT_YIELD_POLICY = 'fixed'
POLICIES = ('fixed', 'reassign')
SOLO_UNAVAILABLE = 'solo_unavailable'


def create_solo_schema(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS solo_state (
            session_id TEXT PRIMARY KEY NOT NULL REFERENCES sessions(session_id),
            solo_press_id TEXT,
            chosen_pitch INTEGER
        )
    ''')


def get_solo_state(connection, session_id):
    row = connection.execute(
        'SELECT solo_press_id, chosen_pitch FROM solo_state WHERE session_id = ?',
        (session_id,),
    ).fetchone()
    if row is None:
        return None
    return row['solo_press_id'], row['chosen_pitch']


def initialize_solo_state(connection, session_id):
    connection.execute('INSERT INTO solo_state (session_id, solo_press_id, chosen_pitch) VALUES (?, NULL, NULL)',
                       (session_id,))


def save_solo_state(connection, session_id, solo_press_id, chosen_pitch):
    updated = connection.execute('''
        UPDATE solo_state SET solo_press_id = ?, chosen_pitch = ? WHERE session_id = ?
    ''', (solo_press_id, chosen_pitch, session_id))
    if updated.rowcount != 1:
        raise RuntimeError('Solo state must be initialized for a solo-enabled session')


def _protected(voices, yield_keyboard_id):
    return {
        voice.pitch for voice in voices
        if voice.foreground or voice.keyboard_id != yield_keyboard_id
    }


def _emit_settle_events(connection, session_id, request_id, old_muted, new_muted, skip_stops=()):
    # Compare each pitch's sounding state before and after the settlement.
    # All stops of the request precede all starts; each batch is pitch-ascending.
    pitches = old_muted | new_muted
    for pitch in sorted(pitches):
        if pitch not in old_muted and pitch in new_muted:
            append_output_event(connection, session_id, 'stop', pitch, request_id)
    for pitch in sorted(pitches):
        if pitch in old_muted and pitch not in new_muted and pitch not in skip_stops:
            append_output_event(connection, session_id, 'start', pitch, request_id)


def _plan_muted(voices, session, current_muted):
    """Plan the muted pitch set that satisfies capacity over these voices.

    Protected pitches always sound. Already muted unprotected pitches resume
    (ascending) while spare sounding slots exist; otherwise they stay muted,
    and the lowest sounding unprotected pitches are muted when slots run out.
    """
    held = {voice.pitch for voice in voices}
    protected = _protected(voices, session.yield_keyboard_id)
    protected_held = {pitch for pitch in protected if pitch in held}
    unprotected_sounding = sorted({
        voice.pitch for voice in voices
        if not voice.muted and voice.pitch not in protected
    })
    unprotected_muted = sorted(pitch for pitch in current_muted if pitch not in protected)

    slots = max(session.polyphony_limit - len(protected_held), 0)
    keep_sounding = list(unprotected_sounding)
    resume = []
    for pitch in unprotected_muted:
        if len(keep_sounding) + len(resume) < slots:
            resume.append(pitch)
        else:
            break
    muted_set = set(pitch for pitch in unprotected_muted if pitch not in resume)
    spare = slots - len(resume)
    if spare < len(keep_sounding):
        muted_set.update(keep_sounding[:len(keep_sounding) - spare])
    return {pitch for pitch in held if pitch not in protected and pitch in muted_set}


def _yieldable(voices, pitch, yield_keyboard_id):
    """A pitch is yieldable when every sounding source is an ordinary voice of
    the yield keyboard. Muted sources are irrelevant: they occupy no slot."""
    sources = [voice for voice in voices if voice.pitch == pitch and not voice.muted]
    return bool(sources) and all(
        not voice.foreground and voice.keyboard_id == yield_keyboard_id for voice in sources
    )


def rebalance(connection, session, request_id, skip_stops=()):
    """Enforce the sounding capacity over all currently held voices."""
    session_id = session.session_id
    voices = active_voices(connection, session_id)
    if not voices:
        return set()
    old_muted = {voice.pitch for voice in voices if voice.muted}
    new_muted = _plan_muted(voices, session, old_muted)

    for pitch in old_muted | new_muted:
        set_voice_muted(connection, session_id, pitch, pitch in new_muted)
    _emit_settle_events(connection, session_id, request_id, old_muted, new_muted, skip_stops)
    return new_muted


def settle_press(connection, session, press_id):
    """Apply solo rules for a newly inserted (provisionally muted) press.

    Returns None without changing state when the press must be rejected;
    otherwise applies muting, events and solo state and returns the muted set.
    """
    session_id = session.session_id
    solo_press_id, chosen_pitch = get_solo_state(connection, session_id)
    if solo_press_id is None:
        solo_press_id, chosen_pitch = None, None

    voices = active_voices(connection, session_id)
    incoming = next(voice for voice in voices if voice.press_id == press_id)
    prior_voices = [voice for voice in voices if voice.press_id != press_id]
    held = {voice.pitch for voice in voices}
    current_muted = {voice.pitch for voice in prior_voices if voice.muted}

    if incoming.foreground:
        if solo_press_id is not None:
            return None  # Only one foreground source may be held at a time.
    else:
        # Muted sources still count as held; a unison join on a pitch already
        # held by an ordinary source (sounding or muted) adds no new pitch.
        existing_ordinary_held = {
            voice.pitch for voice in prior_voices if not voice.foreground
        }
        if incoming.pitch not in existing_ordinary_held:
            if len(existing_ordinary_held) >= session.polyphony_limit:
                return None

    planned = _plan_muted(voices, session, current_muted)
    newly_muted = planned - current_muted

    # Every newly muted pitch must be fully held by yieldable sources.
    for pitch in newly_muted:
        if not _yieldable(voices, pitch, session.yield_keyboard_id):
            return None

    # Protected pitches can never be muted; if they alone exhaust the limit,
    # an overflowing press has nowhere to yield and must be rejected.
    sounding_after = {pitch for pitch in held if pitch not in planned}
    if len(sounding_after) > session.polyphony_limit:
        return None

    if newly_muted:
        if incoming.foreground and solo_press_id is None:
            anchor = min(newly_muted)  # First solo yield: the lowest eligible pitch.
        elif session.yield_policy == 'fixed' and solo_press_id is not None:
            if chosen_pitch not in newly_muted:
                return None  # Fixed anchor became ineligible: reject.
            anchor = chosen_pitch
        else:
            # Outside a solo, or under reassign: keep the anchor while it stays
            # selected, otherwise move to the lowest eligible replacement.
            anchor = chosen_pitch if chosen_pitch in newly_muted else min(newly_muted)
    else:
        anchor = chosen_pitch

    new_muted = {pitch for pitch in held if pitch in planned}
    for pitch in current_muted | new_muted:
        set_voice_muted(connection, session_id, pitch, pitch in new_muted)
    _emit_settle_events(connection, session_id, press_id, current_muted, new_muted)

    if incoming.foreground:
        save_solo_state(connection, session_id, press_id, anchor)
    return new_muted


def settle_release(connection, session, released_voice, request_id):
    """End the solo when its source leaves, then restore muted pitches."""
    state = get_solo_state(connection, session.session_id)
    if state is not None and state[0] == released_voice.press_id:
        save_solo_state(connection, session.session_id, None, None)
    rebalance(connection, session, request_id, skip_stops={released_voice.pitch})
