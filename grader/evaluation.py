"""Despacho do motor de correção, compartilhado por HTTP e diagnóstico."""
from django.conf import settings

from .legacy.runner import avaliar_no_docker_com_json
from .pytest_runner import avaliar_com_pytest


def executar_avaliacao(student_code, exercise_id, config_exercicio):
    if settings.AUTOGRADER_ENGINE == 'pytest':
        return avaliar_com_pytest(student_code, exercise_id, config_exercicio)
    if settings.AUTOGRADER_ENGINE == 'docker':
        return avaliar_no_docker_com_json(student_code, config_exercicio)
    return {'sucesso': False, 'nota': 0, 'detalhes': [], 'baterias': [],
            'erro': 'Motor de correção não configurado. Use pytest ou docker.'}
