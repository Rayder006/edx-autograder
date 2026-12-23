"""Endpoints HTTP do launch LTI, formulário e simulador local."""
import logging
import urllib.parse

from django.conf import settings
from django.core import signing
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
import requests
from requests_oauthlib import OAuth1

from .catalog import IDENTIFIER, exercises, resolve_alias
from .evaluation import executar_avaliacao
from .lti import form_context, launch_context, obter_lti_passports, valid_launch
from .models import Aluno
from .passback import passback
from .presentation import render_submission, text_result
from .submissions import get_submission, lti_scope, remember_lti_context, saved_result, save_submission

logger = logging.getLogger(__name__)


class InputError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _context(request, exercise_id):
    token = request.POST.get('lti_token')
    if token:
        try:
            return form_context(token), token
        except signing.SignatureExpired:
            raise InputError('A sessão expirou. Recarregue a página no EdX.', 403) from None
        except signing.BadSignature:
            raise InputError('Assinatura de sessão inválida.', 403) from None
    if not valid_launch(request):
        raise InputError('Acesso negado: chave ou assinatura LTI inválida.', 403)
    return launch_context(request, exercise_id), None


def _validate_context(params, catalog, exercise_alias, is_form):
    if exercise_alias and not is_form:
        params['custom_exercise_id'] = resolve_alias(exercise_alias, catalog)
        if params['custom_exercise_id'] is None:
            raise InputError('Exercício não encontrado.', 404)
    user_id, exercise_id = params.get('user_id'), params.get('custom_exercise_id')
    if not isinstance(user_id, str) or not user_id or len(user_id) > 255:
        raise InputError('O launch LTI precisa identificar o aluno (user_id).')
    if not isinstance(exercise_id, str) or not IDENTIFIER.fullmatch(exercise_id):
        raise InputError('Identificador de exercício inválido.')
    if exercise_id not in catalog:
        raise InputError('Exercício não configurado no autograder.')


def _student_code(request):
    code = request.POST.get('custom_student_code', '')
    limit = settings.AUTOGRADER_MAX_CODE_BYTES
    if 'code_file' in request.FILES:
        uploaded = request.FILES['code_file']
        if uploaded.size > limit:
            raise InputError('O arquivo Python deve ter no máximo 256 KiB.', 413)
        try:
            code = uploaded.read().decode('utf-8-sig')
        except UnicodeDecodeError:
            raise InputError('O arquivo Python deve usar codificação UTF-8.') from None
    if len(code.encode('utf-8')) > limit:
        raise InputError('O código Python deve ter no máximo 256 KiB.', 413)
    if not code.strip():
        raise InputError('Envie um código Python para correção.')
    return code


def _evaluate(code, exercise_id, exercise):
    try:
        result = executar_avaliacao(code, exercise_id, exercise)
        if not isinstance(result, dict):
            raise ValueError('O avaliador não retornou um relatório.')
        if not result.get('sucesso', True):
            logger.error('Falha ao avaliar %s: %s', exercise_id, result.get('erro'))
            return _unavailable()
        return result
    except Exception:
        logger.exception('Falha no motor de avaliação para %s.', exercise_id)
        return _unavailable()


def _unavailable():
    return {'sucesso': False, 'nota': 0, 'detalhes': [], 'baterias': [],
            'erro': 'Não foi possível corrigir sua solução agora. Tente novamente em instantes.'}


def _submit(request, params, token, exercise, aluno, submission):
    if submission and request.POST.get('retry_passback') == '1':
        result, code = saved_result(submission), submission.student_code
    else:
        code = _student_code(request)
        result = _evaluate(code, params['custom_exercise_id'], exercise)
        if not result.get('sucesso', True):
            if request.POST.get('lti_token'):
                return render_submission(request, params, token, code, result,
                                         status=503, exercise_title=exercise['title'])
            return HttpResponse(result['erro'], status=503, content_type='text/plain; charset=utf-8')
        try:
            submission = save_submission(aluno, params['custom_exercise_id'], code, result,
                                         scope=lti_scope(params), params=params)
        except (ValueError, TypeError, KeyError):
            logger.exception('O avaliador retornou uma nota inválida.')
            raise InputError('O corretor retornou um resultado inválido. Avise o professor.', 503) from None
    confirmed = passback(params, submission)
    if request.POST.get('lti_token'):
        return render_submission(request, params, token, code, result, submission, confirmed,
                                 exercise_title=exercise['title'])
    return text_result(result, confirmed)


@csrf_exempt
@xframe_options_exempt
@require_POST
def lti_grade_endpoint(request, exercise_id=None, exercise_alias=None):
    try:
        params, token = _context(request, exercise_id)
        try:
            catalog = exercises()
        except (OSError, ValueError):
            logger.exception('Falha ao carregar o catálogo de exercícios.')
            raise InputError('O catálogo de exercícios está indisponível. Avise o professor.', 503) from None
        _validate_context(params, catalog, exercise_alias, bool(token))
        exercise = catalog[params['custom_exercise_id']]
        aluno, _ = Aluno.objects.get_or_create(user_id=params['user_id'])
        submission = get_submission(aluno, params['custom_exercise_id'], lti_scope(params))
        if submission and not token:
            submission = remember_lti_context(submission, params)
        is_submission = bool(token) or 'custom_student_code' in request.POST
        token = token or signing.dumps(params)
        if is_submission:
            return _submit(request, params, token, exercise, aluno, submission)
        return render_submission(request, params, token,
                                 code=submission.student_code if submission else '',
                                 result=saved_result(submission) if submission else None,
                                 submission=submission, exercise_title=exercise['title'])
    except InputError as exc:
        return HttpResponse(str(exc), status=exc.status)


def test_launcher_view(request):
    if not settings.DEBUG:
        return HttpResponse('Não encontrado.', status=404)
    catalog = exercises()
    exercise_id = request.GET.get('exercise', 'week_4_fatorial')
    if exercise_id not in catalog:
        exercise_id = next(iter(catalog))
    key, secret = next(iter(obter_lti_passports().items()),
                       (settings.LTI_CONSUMER_KEY, settings.LTI_SHARED_SECRET))
    target = request.build_absolute_uri('/lti/avaliacao/') + '?exercise=' + exercise_id
    payload = {
        'lti_message_type': 'basic-lti-launch-request', 'lti_version': 'LTI-1p0',
        'resource_link_id': exercise_id, 'custom_exercise_id': exercise_id,
        'user_id': 'aluno_test', 'lis_result_sourcedid': 'aluno_test',
        'lis_outcome_service_url': 'https://dummy.edx.org/grades',
    }
    prepared = requests.Request('POST', target, data=payload,
                                auth=OAuth1(key, secret, signature_type='body')).prepare()
    body = prepared.body.decode('utf-8') if isinstance(prepared.body, bytes) else prepared.body
    return render(request, 'grader/simulator.html', {
        'catalog': catalog, 'exercise_id': exercise_id, 'target_url': target,
        'params': dict(urllib.parse.parse_qsl(body)),
    })
