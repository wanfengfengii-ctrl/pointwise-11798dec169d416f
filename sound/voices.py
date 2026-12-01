from dataclasses import dataclass


@dataclass(frozen=True)
class Voice:
    session_id: str
    press_id: str
    keyboard_id: str
    pitch: int
    active: bool = True
    muted: bool = False
    foreground: bool = False


def create_voice_schema(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS voices (
            session_id TEXT NOT NULL,
            press_id TEXT NOT NULL,
            keyboard_id TEXT NOT NULL,
            pitch INTEGER NOT NULL CHECK (pitch BETWEEN 0 AND 127),
            active INTEGER NOT NULL CHECK (active IN (0, 1)),
            muted INTEGER NOT NULL DEFAULT 0 CHECK (muted IN (0, 1)),
            foreground INTEGER NOT NULL DEFAULT 0 CHECK (foreground IN (0, 1)),
            PRIMARY KEY (session_id, press_id),
            FOREIGN KEY (session_id, keyboard_id) REFERENCES session_keyboards(session_id, keyboard_id)
        )
    ''')
    connection.execute('''
        CREATE INDEX IF NOT EXISTS sounding_sources ON voices(session_id, pitch) WHERE active = 1
    ''')
    from session.storage import ensure_column
    ensure_column(connection, 'voices', 'muted', "INTEGER NOT NULL DEFAULT 0 CHECK (muted IN (0, 1))")
    ensure_column(connection, 'voices', 'foreground', "INTEGER NOT NULL DEFAULT 0 CHECK (foreground IN (0, 1))")


def _voice(row):
    return Voice(row['session_id'], row['press_id'], row['keyboard_id'], row['pitch'],
                 bool(row['active']), bool(row['muted']), bool(row['foreground']))


def add_voice(connection, voice):
    connection.execute('INSERT INTO voices VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (voice.session_id, voice.press_id, voice.keyboard_id, voice.pitch,
                        voice.active, voice.muted, voice.foreground))


def get_voice(connection, session_id, press_id):
    row = connection.execute('SELECT * FROM voices WHERE session_id = ? AND press_id = ?',
                             (session_id, press_id)).fetchone()
    return _voice(row) if row is not None else None


def end_voice(connection, voice):
    updated = connection.execute('''
        UPDATE voices SET active = 0 WHERE session_id = ? AND press_id = ? AND active = 1
    ''', (voice.session_id, voice.press_id))
    if updated.rowcount != 1:
        raise RuntimeError('An active source is required to end a voice')


def delete_voice(connection, session_id, press_id):
    connection.execute('DELETE FROM voices WHERE session_id = ? AND press_id = ?',
                       (session_id, press_id))


def set_voice_muted(connection, session_id, pitch, muted):
    connection.execute('''
        UPDATE voices SET muted = ? WHERE session_id = ? AND pitch = ? AND active = 1
    ''', (1 if muted else 0, session_id, pitch))


def set_one_voice_muted(connection, session_id, press_id, muted):
    connection.execute('''
        UPDATE voices SET muted = ? WHERE session_id = ? AND press_id = ? AND active = 1
    ''', (1 if muted else 0, session_id, press_id))


def active_voices(connection, session_id):
    rows = connection.execute('''
        SELECT * FROM voices WHERE session_id = ? AND active = 1 ORDER BY pitch, press_id
    ''', (session_id,))
    return [_voice(row) for row in rows]


def has_active_source(connection, session_id, pitch):
    row = connection.execute('''
        SELECT 1 FROM voices WHERE session_id = ? AND pitch = ? AND active = 1 LIMIT 1
    ''', (session_id, pitch)).fetchone()
    return row is not None


def sounding_pitches(connection, session_id):
    """Distinct pitches with at least one currently sounding (non-muted) source."""
    rows = connection.execute('''
        SELECT DISTINCT pitch FROM voices
        WHERE session_id = ? AND active = 1 AND muted = 0 ORDER BY pitch
    ''', (session_id,))
    return [row['pitch'] for row in rows]


def muted_pitches(connection, session_id):
    """Distinct pitches whose active sources are all muted (still held, temporarily silent)."""
    rows = connection.execute('''
        SELECT DISTINCT pitch FROM voices
        WHERE session_id = ? AND active = 1 AND muted = 1
          AND NOT EXISTS (
              SELECT 1 FROM voices AS sounding
              WHERE sounding.session_id = voices.session_id
                AND sounding.pitch = voices.pitch
                AND sounding.active = 1 AND sounding.muted = 0
          )
        ORDER BY pitch
    ''', (session_id,))
    return [row['pitch'] for row in rows]


def active_pitches(connection, session_id):
    return sounding_pitches(connection, session_id)
