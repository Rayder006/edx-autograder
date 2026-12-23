"""Ferramentas locais para investigar LTI, fora da aplicação de produção."""
import json
import logging
from pathlib import Path
import re

from django.conf import settings
from django.test import Client, override_settings

logger = logging.getLogger(__name__)


def comparar_launch_passback(launch_params, passback_params):
    fields = ('user_id', 'custom_exercise_id', 'lis_result_sourcedid')
    changed = [key for key in fields if launch_params.get(key) != passback_params.get(key)]
    if changed:
        logger.warning('Campos diferentes entre launch e callback: %s', ', '.join(changed))


def executar_replay(replay_file_path, code=None):
    if not settings.DEBUG:
        raise ValueError('Replay só é permitido com DEBUG=True.')
    try:
        payload = json.loads(Path(replay_file_path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    payload.setdefault('custom_exercise_id', 'week_4_fatorial')
    payload.setdefault('user_id', 'aluno_test')
    with override_settings(LTI_BYPASS_SIGNATURE_VERIFICATION=True):
        client = Client()
        response = client.post('/lti/avaliacao/', payload)
        if response.status_code != 200:
            return False
        match = re.search(r'name="lti_token" value="([^"]+)"', response.content.decode())
        if not match:
            return False
        response = client.post('/lti/avaliacao/', {
            'lti_token': match[1], 'custom_student_code': code or 'print("hello world")',
        })
        return response.status_code == 200
