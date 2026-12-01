from arrangement.session_setup import prepare_session_setup
from session.session_book import record_open_session
from session.storage import BusinessError, require_text, write_transaction
from sound.solo import DEFAULT_YIELD_POLICY, POLICIES, initialize_solo_state
from sound.tuning import effective_transposition, initialize_tuning


def _solo_options(body):
    limit = body.get('polyphony_limit')
    yield_keyboard_id = body.get('yield_keyboard_id')
    provided = limit is not None or yield_keyboard_id is not None
    if not provided:
        return None
    if limit is None or yield_keyboard_id is None:
        raise BusinessError(422, 'invalid_field',
                            'polyphony_limit and yield_keyboard_id must be supplied together')
    if type(limit) is not int or not 1 <= limit <= 128:
        raise BusinessError(422, 'invalid_polyphony_limit',
                            'polyphony_limit must be an integer between 1 and 128')
    if not isinstance(yield_keyboard_id, str) or not yield_keyboard_id.strip():
        raise BusinessError(422, 'invalid_field', 'yield_keyboard_id must be a non-blank keyboard identifier')
    policy = body.get('yield_policy', DEFAULT_YIELD_POLICY)
    if policy not in POLICIES:
        raise BusinessError(422, 'invalid_yield_policy',
                            f'yield_policy must be one of {", ".join(POLICIES)}')
    return limit, yield_keyboard_id, policy


def open_session(database, body):
    layout_id = require_text(body.get('layout_id'), 'layout_id')
    solo_options = _solo_options(body)
    with write_transaction(database) as connection:
        setup = prepare_session_setup(connection, layout_id)
        if solo_options is not None:
            limit, yield_keyboard_id, policy = solo_options
            if yield_keyboard_id not in {part.keyboard_id for part in setup.keyboards}:
                raise BusinessError(404, 'keyboard_not_found', 'Keyboard is absent from this layout')
        else:
            limit = yield_keyboard_id = policy = None
        session = record_open_session(connection, setup, limit, yield_keyboard_id,
                                      policy or DEFAULT_YIELD_POLICY)
        initialize_tuning(connection, session.session_id, setup)
        if solo_options is not None:
            initialize_solo_state(connection, session.session_id)
        keyboards = []
        for part in setup.keyboards:
            keyboard = part.to_dict()
            keyboard['transposition'] = effective_transposition(connection, session.session_id, part.keyboard_id)
            keyboards.append(keyboard)
        result = {
            'session_id': session.session_id,
            'layout_id': layout_id,
            'status': session.status,
            'keyboards': keyboards,
        }
        if solo_options is not None:
            result['polyphony_limit'] = limit
            result['yield_keyboard_id'] = yield_keyboard_id
            result['yield_policy'] = policy
        return result
