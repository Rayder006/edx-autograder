"""Apresentação do resultado; não autentica nem executa submissões."""
from copy import deepcopy

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render

from .feedback import case_feedback
from .submissions import lti_context


def display_result(result):
    """O valor por bateria é exibido uma vez; casos não têm peso individual."""
    result = deepcopy(result)
    for battery in result.get('baterias', []):
        battery['peso_exibicao'] = f"{battery.get('peso', 0) * 10:.1f}"
    for case in result.get('detalhes', []):
        # Relatórios anteriores usavam o nome da função Pytest como título.
        description = case.get('descricao', '')
        if description.startswith('test_'):
            _, separator, inputs = description.partition(' — ')
            case['descricao'] = (case.get('bateria_desc') or 'Teste') + separator + inputs
        case['feedback'] = case_feedback(case)
        if 'peso' in case and not result.get('baterias'):
            case['peso_exibicao'] = f"{case['peso'] * 10:.1f}"
        else:
            case.pop('peso_exibicao', None)
    return result


def render_submission(request, params, token, code='', result=None, submission=None,
                       passback_status=None, status=200, exercise_title=None):
    if passback_status is None and submission and submission.lti_context == lti_context(params):
        passback_status = submission.passback_success
        if submission.passback_score != submission.nota / 10.0 and passback_status:
            passback_status = None
    result = display_result(result) if result is not None else None
    details = result.get('detalhes', []) if result else []
    return render(request, settings.AUTOGRADER_IFRAME_TEMPLATE, {
        'exercise_id': params['custom_exercise_id'],
        'exercise_name': exercise_title or params['custom_exercise_id'],
        'lti_token': token,
        'student_code': code,
        'resultado': result,
        'nota_10': round(result.get('nota', 0) * 10, 1) if result else 0,
        'passou_count': sum(1 for case in details if case.get('passou')),
        'total_count': len(details),
        'passback_failed': passback_status is False,
        'can_retry_passback': bool(
            submission and params.get('lis_outcome_service_url')
            and params.get('lis_result_sourcedid') and passback_status is not True
        ),
    }, status=status)


def text_result(result, passback_status):
    lines = ['O resultado dos testes com seu programa foi:']
    for battery in result.get('baterias', []):
        state = 'Passou' if battery['passou'] else 'Falhou'
        lines.append(f"Bateria {battery['descricao']} [{battery['peso'] * 10:.1f} pontos]: {state}")
    for case in result.get('detalhes', []):
        state = 'Passou' if case.get('passou') else 'Falhou'
        lines.append(f"{case.get('descricao', 'Teste')}: {state}")
        if not case.get('passou'):
            lines.append(case_feedback(case))
    if result.get('erro'):
        lines.append(result['erro'])
    lines.append(f"Nota Final: {round(result['nota'] * 10, 1)}/10.0")
    if passback_status is False:
        lines.append('A nota foi salva, mas o EdX não confirmou o recebimento. Envie novamente para retransmitir.')
    return HttpResponse('\n'.join(lines), content_type='text/plain; charset=utf-8')
