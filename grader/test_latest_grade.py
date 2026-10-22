import io
import os
from unittest.mock import patch

import pytest
from django.core import signing
from django.core.exceptions import FieldDoesNotExist
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from grader.feedback import case_feedback, readable_value
from grader.models import Submissao
from grader.pytest_runner import avaliar_com_pytest


def result(score, **extra):
    return {'sucesso': True, 'nota': score, 'baterias': [], 'detalhes': [], **extra}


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
        env = patch.dict(os.environ, {'LTI_FORCE_EVALUATION_SCORE': ''})
        env.start()
        self.addCleanup(env.stop)

    def submit(self, code):
        return self.client.post('/lti/avaliacao/', {
            'lti_token': self.token, 'custom_student_code': code,
        })

    @patch('grader.views.executar_avaliacao', side_effect=[result(1), result(.2), result(0)])
    @patch('grader.views.enviar_nota_ao_edx', return_value=True)
    def test_ten_can_be_followed_by_lower_grade_and_zero(self, send, evaluate):
        for code in ['first', 'second', 'third']:
            response = self.submit(code)
            self.assertContains(response, 'Enviar Novamente')
        submission = Submissao.objects.get()
        self.assertEqual((submission.nota, submission.tentativas), (0, 3))
        self.assertEqual(submission.student_code, 'third')
        self.assertEqual(submission.resultado_json['nota'], 0)
        self.assertEqual(evaluate.call_count, 3)
        self.assertEqual([call.args[2] for call in send.call_args_list], [1, .2, 0])
        self.assertNotContains(response, 'Maior nota')

    @patch('grader.views.executar_avaliacao', side_effect=[result(1), result(.2)])
    @patch('grader.views.enviar_nota_ao_edx', side_effect=[True, False, True])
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
    @patch('grader.views.enviar_nota_ao_edx', return_value=True)
    def test_previously_confirmed_higher_score_is_pending_too(self, send, evaluate):
        self.submit('latest')
        Submissao.objects.update(passback_success=True, passback_score=1)
        call_command('retry_lti_passbacks', stdout=io.StringIO())
        self.assertEqual(send.call_args.args[2], .2)
        self.assertEqual(send.call_count, 2)

    @patch('grader.views.executar_avaliacao', side_effect=[
        result(1), {'sucesso': False, 'nota': 0, 'detalhes': [], 'erro': 'Docker indisponível'},
    ])
    @patch('grader.views.enviar_nota_ao_edx', return_value=True)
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
    @patch('grader.views.enviar_nota_ao_edx', return_value=True)
    def test_iframe_feedback_preserves_lines_and_escapes_html(self, send, evaluate):
        response = self.submit('print(0)')
        self.assertContains(response, 'Resposta esperada: Olá, aluno!\nSegunda linha')
        self.assertContains(response, 'Resposta obtida: &lt;script&gt;alert(1)&lt;/script&gt;\nOutra linha')
        self.assertNotContains(response, '<script>alert(1)</script>')


class FeedbackFormattingTests(SimpleTestCase):
    def test_empty_and_missing_return_are_explained(self):
        self.assertEqual(readable_value(''), '(nenhuma saída)')
        self.assertEqual(readable_value(None), 'None (nenhum valor retornado)')

    def test_values_are_readable_without_python_escaped_strings(self):
        self.assertEqual(readable_value('Olá\nmundo'), 'Olá\nmundo')
        self.assertEqual(readable_value([1, 2, 3]), '[1, 2, 3]')

    def test_feedback_combines_comparison_and_execution_error(self):
        feedback = case_feedback({'esperado': 'primo', 'saida_aluno': '', 'erro': 'ValueError: número inválido'})
        self.assertIn('Resposta esperada: primo\nResposta obtida: (nenhuma saída)', feedback)
        self.assertIn('Erro de execução: ValueError: número inválido', feedback)


@pytest.mark.docker
class PytestFeedbackTests(SimpleTestCase):
    def test_script_wrong_output_shows_actual_text_without_pytest_noise(self):
        report = avaliar_com_pytest('input()\nprint("Olá, aluno!")\n', 'week_2_dezenas')
        case = report['detalhes'][0]
        self.assertEqual(case['saida_aluno'], 'Olá, aluno!\n')
        self.assertEqual(case['esperado'], 'O dígito das dezenas é 1')
        self.assertEqual(case['erro'], '')

    def test_script_no_output_is_explained(self):
        report = avaliar_com_pytest('pass', 'week_2_dezenas')
        self.assertEqual(report['detalhes'][0]['saida_aluno'], '(nenhuma saída)')

    def test_function_actual_return_is_captured(self):
        report = avaliar_com_pytest('def maximo(a, b):\n    return -123\n', 'week_5_maximo_2')
        case = report['detalhes'][0]
        self.assertEqual((case['esperado'], case['saida_aluno']), ('4', '-123'))
        self.assertEqual(case['erro'], '')

    def test_function_without_return_is_explained(self):
        report = avaliar_com_pytest('def maximo(a, b):\n    pass\n', 'week_5_maximo_2')
        self.assertEqual(report['detalhes'][0]['saida_aluno'], 'None (nenhum valor retornado)')

    def test_execution_error_keeps_readable_reason(self):
        report = avaliar_com_pytest('raise ValueError("Número inválido: assert x")\n', 'week_2_dezenas')
        case = report['detalhes'][0]
        self.assertIn('ValueError: Número inválido: assert x', case['erro'])
        self.assertNotIn('Traceback', case['erro'])
        self.assertEqual(case['saida_aluno'], '(nenhuma saída)')


class LatestGradeMigrationTests(TransactionTestCase):
    def test_upgrade_keeps_latest_and_invalidates_old_higher_passback(self):
        previous = [('grader', '0004_lti_context_and_delivery')]
        executor = MigrationExecutor(connection)
        executor.migrate(previous)
        old = executor.loader.project_state(previous).apps
        aluno = old.get_model('grader', 'Aluno').objects.create(user_id='latest-migration')
        old.get_model('grader', 'Submissao').objects.create(
            aluno=aluno, exercise_id='week_2_dezenas', nota=2, maior_nota=10,
            tentativas=3, student_code='latest code', resultado_json=result(.2),
            passback_success=True, passback_score=1,
        )
        try:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            submission = Submissao.objects.get()
            self.assertEqual((submission.nota, submission.tentativas), (2, 3))
            self.assertEqual(submission.student_code, 'latest code')
            self.assertIsNone(submission.passback_success)
            with self.assertRaises(FieldDoesNotExist):
                Submissao._meta.get_field('maior_nota')
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
