import io
from django.core import signing
from django.core.management import call_command
from django.test import TestCase
from grader.models import Submissao
from unittest.mock import patch


def result(score, **extra):
    return {'sucesso': True, 'nota': score, 'baterias': [], 'detalhes': [
        {'descricao': 'Caso de teste', 'passou': score == 1},
    ], **extra}


class LatestGradeTests(TestCase):
    def setUp(self):
        self.params = {
            'oauth_consumer_key': 'latest-key', 'user_id': 'latest-student',
            'custom_exercise_id': 'week_2_dezenas', 'context_id': 'latest-course',
            'resource_link_id': 'latest-resource',
            'lis_outcome_service_url': 'https://edx.example/outcomes',
            'lis_result_sourcedid': 'opaque-result',
        }
        self.token = signing.dumps(self.params)

    def submit(self, code):
        return self.client.post('/lti/avaliacao/', {
            'lti_token': self.token, 'custom_student_code': code,
        })

    @patch('grader.views.executar_avaliacao', side_effect=[result(1), result(.2), result(0), result(0)])
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_ten_can_be_followed_by_lower_grade_and_zero(self, send, evaluate):
        for code in ['first', 'second', 'third', 'fourth']:
            response = self.submit(code)
            self.assertContains(response, 'Enviar novamente')
        submission = Submissao.objects.get()
        self.assertEqual((submission.nota, submission.tentativas), (0, 4))
        self.assertEqual(submission.student_code, 'fourth')
        self.assertEqual(submission.resultado_json['nota'], 0)
        self.assertEqual(evaluate.call_count, 4)
        self.assertEqual([call.args[2] for call in send.call_args_list], [1, .2, 0, 0])
        self.assertNotContains(response, 'Maior nota')

    @patch('grader.views.executar_avaliacao', side_effect=[result(1), result(.2)])
    @patch('grader.passback.enviar_nota_ao_edx', side_effect=[True, False, True])
    def test_failed_lower_grade_can_be_retried_without_regrading(self, send, evaluate):
        self.submit('first')
        self.submit('second')
        call_command('retry_lti_passbacks', stdout=io.StringIO())
        submission = Submissao.objects.get()
        self.assertEqual((submission.nota, submission.tentativas), (2, 2))
        self.assertEqual(submission.passback_score, .2)
        self.assertIs(submission.passback_success, True)
        self.assertEqual(evaluate.call_count, 2)
        self.assertEqual(send.call_args.args[2], .2)

    @patch('grader.views.executar_avaliacao', return_value=result(.2))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_previously_confirmed_higher_score_is_pending_too(self, send, evaluate):
        self.submit('latest')
        Submissao.objects.update(passback_success=True, passback_score=1)
        call_command('retry_lti_passbacks', stdout=io.StringIO())
        self.assertEqual(send.call_args.args[2], .2)
        self.assertEqual(send.call_count, 2)

    @patch('grader.views.executar_avaliacao', side_effect=[
        result(1), {'sucesso': False, 'nota': 0, 'detalhes': [], 'erro': 'Docker indisponível'},
    ])
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_operational_failure_still_does_not_overwrite_last_grade(self, send, evaluate):
        self.submit('valid')
        self.assertEqual(self.submit('not-evaluated').status_code, 503)
        submission = Submissao.objects.get()
        self.assertEqual((submission.nota, submission.tentativas), (10, 1))
        self.assertEqual(submission.student_code, 'valid')
        self.assertEqual(send.call_count, 1)

    @patch('grader.views.executar_avaliacao', return_value=result(0, detalhes=[{
        'descricao': 'Comparação de saída', 'passou': False,
        'esperado': 'Olá, aluno!\nSegunda linha', 'saida_aluno': '<script>alert(1)</script>\nOutra linha',
    }]))
    @patch('grader.passback.enviar_nota_ao_edx', return_value=True)
    def test_iframe_feedback_preserves_lines_and_escapes_html(self, send, evaluate):
        response = self.submit('print(0)')
        self.assertContains(response, 'Resposta esperada: Olá, aluno!\nSegunda linha')
        self.assertContains(response, 'Resposta obtida: &lt;script&gt;alert(1)&lt;/script&gt;\nOutra linha')
        self.assertNotContains(response, '<script>alert(1)</script>')
