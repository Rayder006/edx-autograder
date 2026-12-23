import io
import json
import os
import requests
import time
from datetime import timedelta
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from grader.models import Aluno, LTILaunchNonce, Submissao
from grader.passback import enviar_nota_ao_edx
from grader.submissions import lti_scope, save_submission
from requests_oauthlib import OAuth1
from unittest.mock import patch


KEY, SECRET = 'infrastructure-key', 'infrastructure-secret'

def report(score):
    return {'sucesso': True, 'nota': score, 'baterias': [], 'detalhes': []}


class LTIInfrastructureTests(TestCase):
    def setUp(self):
        env = override_settings(**{'LTI_PASSPORTS': json.dumps({KEY: SECRET, 'other-key': SECRET}), 'LTI_BYPASS_SIGNATURE_VERIFICATION': False})
        env.enable()
        self.addCleanup(env.disable)
        self.params = {
            'oauth_consumer_key': KEY, 'user_id': 'infrastructure-user',
            'context_id': 'course-one', 'resource_link_id': 'component-one',
            'custom_exercise_id': 'week_2_dezenas',
            'lis_outcome_service_url': 'https://edx.example/outcomes',
            'lis_result_sourcedid': 'opaque:%/&resultado',
        }

    def prepare(self, *, timestamp=None, nonce=None, key=KEY, **params):
        payload = {**self.params, **params}
        payload.pop('oauth_consumer_key')
        return requests.Request(
            'POST', 'http://testserver/lti/avaliacao/', data=payload,
            auth=OAuth1(key, SECRET, signature_type='body', timestamp=timestamp, nonce=nonce),
        ).prepare()

    def launch(self, **params):
        return self.send(self.prepare(**params))

    def send(self, prepared):
        return self.client.post('/lti/avaliacao/', prepared.body,
                                content_type='application/x-www-form-urlencoded')

    def submit(self, params=None, code='print(1)'):
        return self.client.post('/lti/avaliacao/', {
            'lti_token': signing.dumps(params or self.params), 'custom_student_code': code,
        })

    def test_launch_replay_is_rejected(self):
        prepared = self.prepare()
        self.assertEqual(self.send(prepared).status_code, 200)
        self.assertEqual(self.send(prepared).status_code, 403)
        self.assertEqual(LTILaunchNonce.objects.count(), 1)

    def test_old_or_future_timestamp_is_rejected(self):
        for delta in (-6000, 6000):
            self.assertEqual(self.launch(timestamp=str(int(time.time()) + delta)).status_code, 403)
        self.assertFalse(Aluno.objects.exists())

    def test_nonce_is_scoped_by_consumer(self):
        self.assertEqual(self.launch(nonce='same-nonce').status_code, 200)
        self.assertEqual(self.launch(nonce='same-nonce', key='other-key').status_code, 200)
        self.assertEqual(LTILaunchNonce.objects.count(), 2)

    def test_expired_nonces_are_cleaned(self):
        LTILaunchNonce.objects.create(digest='expired', expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.launch().status_code, 200)
        self.assertFalse(LTILaunchNonce.objects.filter(pk='expired').exists())

    def test_external_https_proxy_url_is_used_for_launch_signature(self):
        prepared = requests.Request(
            'POST', 'https://localhost/lti/avaliacao/', data=self.params,
            auth=OAuth1(KEY, SECRET, signature_type='body'),
        ).prepare()
        response = self.client.post('/lti/avaliacao/', prepared.body,
                                    content_type='application/x-www-form-urlencoded',
                                    HTTP_X_FORWARDED_HOST='localhost', HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('X-Frame-Options', response.headers)

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_courses_components_and_consumers_have_independent_grades(self, send, evaluate):
        contexts = [self.params, {**self.params, 'context_id': 'course-two'},
                    {**self.params, 'resource_link_id': 'component-two'},
                    {**self.params, 'oauth_consumer_key': 'other-key'}]
        for context in contexts:
            self.assertEqual(self.submit(context).status_code, 200)
        self.assertEqual(Submissao.objects.count(), 4)
        self.assertEqual(list(Submissao.objects.values_list('tentativas', flat=True)), [1] * 4)

    @patch('grader.views.executar_avaliacao', return_value=report(1))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_maximum_in_other_course_does_not_block_correction(self, send, evaluate):
        self.assertEqual(self.submit().status_code, 200)
        self.assertEqual(self.submit({**self.params, 'context_id': 'other-course'}).status_code, 200)
        self.assertEqual(evaluate.call_count, 2)

    def test_legacy_record_is_adopted_only_once(self):
        aluno = Aluno.objects.create(user_id=self.params['user_id'])
        original = save_submission(aluno, 'week_2_dezenas', 'old code', report(.85))
        self.assertEqual(self.launch().context['nota_10'], 8.5)
        self.assertEqual(self.launch(context_id='other-course').context['nota_10'], 0)
        original.refresh_from_db()
        self.assertEqual(original.lti_scope, lti_scope(self.params))
        self.assertEqual(original.tentativas, 1)
        self.assertEqual(original.student_code, 'old code')

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=False)
    def test_failed_callback_is_persisted_and_survives_reopen(self, send, evaluate):
        self.assertEqual(self.submit().status_code, 200)
        submission = Submissao.objects.get()
        self.assertIs(submission.passback_success, False)
        self.assertIsNotNone(submission.passback_attempted_at)
        self.assertEqual(submission.lti_context['lis_result_sourcedid'], self.params['lis_result_sourcedid'])
        self.assertNotIn('oauth_signature', submission.lti_context)
        self.assertContains(self.launch(), 'Reenviar nota ao EdX')

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_successful_callback_persisted_and_not_offered_again_on_reopen(self, send, evaluate):
        self.submit()
        submission = Submissao.objects.get()
        self.assertIs(submission.passback_success, True)
        self.assertEqual(submission.passback_score, .8)
        self.assertNotContains(self.launch(), 'Reenviar nota ao EdX')

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_new_outcome_identifier_is_remembered_without_grading_again(self, send, evaluate):
        self.submit()
        self.assertContains(self.launch(lis_result_sourcedid='new-result'), 'Reenviar nota ao EdX')
        submission = Submissao.objects.get()
        self.assertEqual(submission.lti_context['lis_result_sourcedid'], 'new-result')
        self.assertIsNone(submission.passback_success)
        self.assertEqual(submission.tentativas, 1)

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', side_effect=[False, True])
    def test_management_retry_uses_saved_target_and_does_not_regrade(self, send, evaluate):
        self.submit()
        call_command('retry_lti_passbacks', stdout=io.StringIO())
        submission = Submissao.objects.get()
        self.assertIs(submission.passback_success, True)
        self.assertEqual(submission.tentativas, 1)
        self.assertEqual(evaluate.call_count, 1)
        self.assertEqual(send.call_args.args[:3], (
            self.params['lis_outcome_service_url'], self.params['lis_result_sourcedid'], .8,
        ))
        call_command('retry_lti_passbacks', stdout=io.StringIO())
        self.assertEqual(send.call_count, 2)

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=False)
    def test_management_dry_run_never_sends_and_failed_retry_is_reported(self, send, evaluate):
        self.submit()
        call_command('retry_lti_passbacks', dry_run=True, stdout=io.StringIO())
        self.assertEqual(send.call_count, 1)
        with self.assertRaises(CommandError):
            call_command('retry_lti_passbacks', stdout=io.StringIO())

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', side_effect=ValueError('bad configuration'))
    def test_unexpected_callback_error_keeps_grade_and_marks_retry(self, send, evaluate):
        self.assertEqual(self.submit().status_code, 200)
        submission = Submissao.objects.get()
        self.assertEqual(submission.nota, 8)
        self.assertIs(submission.passback_success, False)

    @patch('grader.passback.enviar_nota_ao_edx')
    @patch('grader.views.executar_avaliacao', return_value=report(float('nan')))
    def test_invalid_grade_is_not_persisted_or_sent(self, evaluate, send):
        self.assertEqual(self.submit().status_code, 503)
        self.assertFalse(Submissao.objects.exists())
        send.assert_not_called()

    def test_database_prevents_duplicate_scoped_submissions(self):
        aluno = Aluno.objects.create(user_id='unique-test')
        save_submission(aluno, 'week_2_dezenas', 'pass', report(.5), scope='one')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Submissao.objects.create(aluno=aluno, exercise_id='week_2_dezenas', lti_scope='one')

    @patch('grader.views.executar_avaliacao')
    def test_oversized_code_and_file_rejected_before_evaluation(self, evaluate):
        self.assertEqual(self.submit(code='a' * (256 * 1024 + 1)).status_code, 413)
        response = self.client.post('/lti/avaliacao/', {
            'lti_token': signing.dumps(self.params),
            'code_file': SimpleUploadedFile('large.py', b'a' * (256 * 1024 + 1)),
        })
        self.assertEqual(response.status_code, 413)
        evaluate.assert_not_called()

    @patch('grader.views.executar_avaliacao', return_value=report(.8))
    @patch('grader.passback.enviar_nota_ao_edx', side_effect=[False, True])
    def test_retry_limit_does_not_get_stuck_on_non_graded_launches(self, send, evaluate):
        # Contextos sem callback não podem consumir o limite antes dos pendentes.
        aluno = Aluno.objects.create(user_id='no-outcomes')
        save_submission(aluno, 'week_2_dezenas', 'pass', report(.5), params={
            'oauth_consumer_key': KEY, 'context_id': 'ungraded',
        })
        self.submit()
        call_command('retry_lti_passbacks', limit=1, stdout=io.StringIO())
        self.assertEqual(send.call_count, 2)


class PassbackEnvironmentTests(SimpleTestCase):
    @patch('grader.passback.requests.Session.send')
    def test_infrastructure_ca_and_proxy_are_used_without_disabling_tls(self, send):
        response = requests.Response()
        response.status_code = 200
        response._content = b'<imsx_POXEnvelopeResponse><imsx_statusInfo><imsx_codeMajor>success</imsx_codeMajor></imsx_statusInfo></imsx_POXEnvelopeResponse>'
        send.return_value = response
        with patch.dict(os.environ, {
            'REQUESTS_CA_BUNDLE': '/srv/certificates/usp.pem',
            'HTTPS_PROXY': 'http://proxy.example:3128', 'NO_PROXY': '',
        }):
            self.assertTrue(enviar_nota_ao_edx('https://edx.example/grades', 'opaque', .5, KEY, SECRET))
        self.assertEqual(send.call_args.kwargs['verify'], '/srv/certificates/usp.pem')
        self.assertEqual(send.call_args.kwargs['proxies']['https'], 'http://proxy.example:3128')
        self.assertIs(send.call_args.kwargs['allow_redirects'], False)

    @patch('grader.passback.requests.Session.send')
    def test_non_outcomes_xml_cannot_confirm_a_grade(self, send):
        response = requests.Response()
        response.status_code = 200
        response._content = b'<html><imsx_codeMajor>success</imsx_codeMajor></html>'
        send.return_value = response
        self.assertFalse(enviar_nota_ao_edx('https://edx.example/grades', 'opaque', .5, KEY, SECRET))
