import json
import requests
import threading
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connections
from django.test import TestCase, TransactionTestCase, override_settings
from grader.models import Aluno, Submissao
from grader.passback import passback as _passback
from grader.submissions import save_submission
from requests_oauthlib import OAuth1
from tests.support.forms import FormParser
from unittest.mock import patch


SECRET = 'regression-secret'

KEY = 'regression-key'

SOLUTION = 'n = int(input())\nprint(f"O dígito das dezenas é {(n // 10) % 10}")\n'

def result(score, **extra):
    return {'sucesso': True, 'nota': score, 'baterias': [], 'detalhes': [
        {'descricao': 'Caso de teste', 'passou': score == 1},
    ], **extra}



class SubmissionFlowTests(TestCase):
    def setUp(self):
        env = override_settings(**{'LTI_PASSPORTS': json.dumps({KEY: SECRET}), 'LTI_BYPASS_SIGNATURE_VERIFICATION': False})
        env.enable()
        self.addCleanup(env.disable)
        self.params = {
            'oauth_consumer_key': KEY, 'user_id': 'student-regression',
            'custom_exercise_id': 'week_2_dezenas',
            'lis_result_sourcedid': 'course:resource:user&1',
            'lis_outcome_service_url': 'https://edx.example/outcomes',
        }
        self.token = signing.dumps(self.params)
        self.aluno = Aluno.objects.create(user_id=self.params['user_id'])

    def signed_post(self, path='/lti/avaliacao/?exercise=week_2_dezenas', **extra):
        payload = {**self.params, 'oauth_signature_method': 'HMAC-SHA1', **extra}
        payload.pop('oauth_consumer_key')
        prepared = requests.Request(
            'POST', 'http://testserver' + path, data=payload,
            auth=OAuth1(KEY, client_secret=SECRET, signature_type='body'),
        ).prepare()
        return self.client.post(path, data=prepared.body, content_type='application/x-www-form-urlencoded')

    @patch('grader.views.executar_avaliacao')
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_form_saves_json_attempt_count_and_latest_score(self, send, evaluate):
        evaluate.side_effect = [result(.8), result(.4)]
        for code in ['print(8)', 'print(4)']:
            response = self.client.post('/lti/avaliacao/', {'lti_token': self.token, 'custom_student_code': code})
            self.assertEqual(response.status_code, 200)
        submission = Submissao.objects.get()
        self.assertEqual((submission.nota, submission.tentativas), (4, 2))
        self.assertIsInstance(submission.resultado_json, dict)
        self.assertEqual(send.call_args.args[2], .4)
        self.assertEqual(response.context['nota_10'], 4)
        self.assertNotContains(response, 'Maior nota')

    @patch('grader.views.executar_avaliacao')
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_direct_submission_sends_latest_score_even_if_lower(self, send, evaluate):
        evaluate.side_effect = [result(.85), result(.2)]
        self.assertEqual(self.signed_post(custom_student_code='print(1)').status_code, 200)
        self.assertEqual(self.signed_post(custom_student_code='print(2)').status_code, 200)
        self.assertEqual(send.call_args.args[2], .2)
        self.assertEqual(Submissao.objects.get().tentativas, 2)

    @patch('grader.views.executar_avaliacao', return_value=result(1))
    @patch('grader.passback.enviar_nota_ao_edx', side_effect=[False, True])
    def test_maximum_score_can_retry_failed_passback(self, send, evaluate):
        response = self.client.post('/lti/avaliacao/', {'lti_token': self.token, 'custom_student_code': SOLUTION})
        self.assertContains(response, 'Reenviar nota ao EdX')
        reopened = self.signed_post()
        self.assertContains(reopened, 'Reenviar nota ao EdX')
        response = self.client.post('/lti/avaliacao/', {
            'lti_token': reopened.context['lti_token'], 'retry_passback': '1',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(evaluate.call_count, 1)
        self.assertEqual(Submissao.objects.get().tentativas, 1)

    @patch('grader.views.executar_avaliacao')
    @patch('grader.passback.enviar_nota_ao_edx')
    def test_infrastructure_failure_does_not_record_zero_or_send_grade(self, send, evaluate):
        evaluate.return_value = {'sucesso': False, 'nota': 0, 'detalhes': [], 'erro': 'Docker indisponível'}
        response = self.client.post('/lti/avaliacao/', {'lti_token': self.token, 'custom_student_code': SOLUTION})
        self.assertContains(response, 'Não foi possível corrigir sua solução', status_code=503)
        self.assertNotContains(response, 'Docker', status_code=503)
        self.assertNotContains(response, 'Nota desta tentativa', status_code=503)
        self.assertFalse(Submissao.objects.exists())
        send.assert_not_called()

    @patch('grader.views.executar_avaliacao', side_effect=OSError('temporary failure'))
    def test_unexpected_engine_failure_has_useful_response(self, evaluate):
        response = self.client.post('/lti/avaliacao/', {'lti_token': self.token, 'custom_student_code': SOLUTION})
        self.assertEqual(response.status_code, 503)
        self.assertFalse(Submissao.objects.exists())

    @patch('grader.views.executar_avaliacao', return_value=result(.7))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_utf8_file_upload(self, send, evaluate):
        upload = SimpleUploadedFile('solucao.py', ('\ufeff' + SOLUTION).encode('utf-8'))
        response = self.client.post('/lti/avaliacao/', {'lti_token': self.token, 'code_file': upload})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(evaluate.call_args.args[0], SOLUTION)

    def test_invalid_utf8_file_rejected(self):
        response = self.client.post('/lti/avaliacao/', {
            'lti_token': self.token, 'code_file': SimpleUploadedFile('bad.py', b'\xff'),
        })
        self.assertEqual(response.status_code, 400)

    def test_invalid_signature_rejected(self):
        self.assertEqual(self.client.post('/lti/avaliacao/', {
            **self.params, 'oauth_signature_method': 'HMAC-SHA1', 'oauth_signature': 'invalid',
        }).status_code, 403)

    def test_tampered_token_rejected(self):
        self.assertEqual(self.client.post('/lti/avaliacao/', {
            'lti_token': self.token + 'x', 'custom_student_code': SOLUTION,
        }).status_code, 403)

    @patch('django.core.signing.time.time', return_value=1)
    def test_expired_token_rejected(self, clock):
        token = signing.dumps(self.params)
        clock.return_value = 7200
        self.assertEqual(self.client.post('/lti/avaliacao/', {'lti_token': token}).status_code, 403)

    def test_query_parameters_signed_by_oauthlib(self):
        self.assertEqual(self.signed_post().status_code, 200)

    def test_default_https_port_is_normalized(self):
        url = 'https://testserver:443/lti/avaliacao/?exercise=week_2_dezenas'
        prepared = requests.Request('POST', url, data=self.params, auth=OAuth1(
            KEY, client_secret=SECRET, signature_type='body',
        )).prepare()
        response = self.client.post(
            '/lti/avaliacao/?exercise=week_2_dezenas', data=prepared.body,
            content_type='application/x-www-form-urlencoded', secure=True, HTTP_HOST='testserver:443',
        )
        self.assertEqual(response.status_code, 200)

    @override_settings(DEBUG=False)
    def test_signature_bypass_is_disabled_in_production(self):
        with override_settings(**{'LTI_BYPASS_SIGNATURE_VERIFICATION': True}):
            self.assertEqual(self.client.post('/lti/avaliacao/', self.params).status_code, 403)

    def test_legacy_path_with_and_without_slash(self):
        for path in ['/lti/introcomp2024/paridade', '/lti/introcomp2024/paridade/']:
            response = self.signed_post(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['exercise_id'], 'week_3_paridade')
            self.assertNotIn('X-Frame-Options', response.headers)

    def test_unknown_exercise_and_traversal_rejected(self):
        for exercise in ['not_configured', '../../settings']:
            response = self.signed_post('/lti/avaliacao/', custom_exercise_id=exercise)
            self.assertEqual(response.status_code, 400)

    def test_launch_shows_latest_score_consistently(self):
        save_submission(self.aluno, 'week_2_dezenas', SOLUTION, result(.9))
        save_submission(self.aluno, 'week_2_dezenas', 'print(0)', result(.2))
        response = self.signed_post()
        self.assertEqual(response.context['nota_10'], 2)
        self.assertNotContains(response, 'Maior nota')

    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_passback_refreshes_latest_score_from_database(self, send):
        earlier = save_submission(self.aluno, 'week_2_dezenas', 'pass', result(.9))
        save_submission(self.aluno, 'week_2_dezenas', SOLUTION, result(.2))
        self.assertTrue(_passback(self.params, earlier))
        self.assertEqual(send.call_args.args[2], .2)

    def test_missing_battery_case_cannot_receive_full_points(self):
        from grader.legacy.scoring import calcular_nota_baterias
        config = {'baterias': [{'nome': 'bat', 'peso': 1, 'testes': [{}, {}]}]}
        report = calcular_nota_baterias(config, [{'bateria_idx': 0, 'passou': True}])
        self.assertEqual(report['nota'], 0)

    @override_settings(DEBUG=True)
    def test_simulator_form_has_valid_signature(self):
        with override_settings(LTI_CONSUMER_KEY=KEY, LTI_SHARED_SECRET=SECRET):
            response = self.client.get('/lti/test-launcher/?exercise=week_3_paridade')
        self.assertEqual(response.status_code, 200)
        parser = FormParser()
        parser.feed(response.content.decode())
        path = parser.action.removeprefix('http://testserver')
        self.assertEqual(self.client.post(path, parser.fields).status_code, 200)

    @override_settings(DEBUG=False)
    def test_simulator_not_available_in_production(self):
        self.assertEqual(self.client.get('/lti/test-launcher/').status_code, 404)


class ConcurrentSubmissionTests(TransactionTestCase):
    def test_parallel_attempts_keep_latest_score_and_count(self):
        aluno = Aluno.objects.create(user_id='parallel-user')
        gate = threading.Barrier(3)
        errors = []

        def submit(score):
            close_old_connections()
            try:
                gate.wait(timeout=10)
                save_submission(aluno, 'week_2_dezenas', 'pass', result(score))
            except Exception as error:
                errors.append(error)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=submit, args=(score,)) for score in [.9, .3, .6]]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        self.assertFalse(errors, errors)
        submission = Submissao.objects.get()
        self.assertIn(submission.nota, [9, 3, 6])
        self.assertEqual(submission.nota, submission.resultado_json['nota'] * 10)
        self.assertEqual(submission.tentativas, 3)
        submission = save_submission(aluno, 'week_2_dezenas', 'latest', result(.2))
        self.assertEqual(submission.nota, 2)
        self.assertEqual(submission.tentativas, 4)
