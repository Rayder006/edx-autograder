import json
from django.core.exceptions import FieldDoesNotExist
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from grader.models import Submissao


SOLUTION = 'n = int(input())\nprint(f"O dígito das dezenas é {(n // 10) % 10}")\n'

def result(score, **extra):
    return {'sucesso': True, 'nota': score, 'baterias': [], 'detalhes': [
        {'descricao': 'Caso de teste', 'passou': score == 1},
    ], **extra}


class LegacyMigrationTests(TransactionTestCase):
    def test_upgrade_preserves_old_grade_and_json(self):
        executor = MigrationExecutor(connection)
        executor.migrate([('grader', '0001_initial')])
        old = executor.loader.project_state([('grader', '0001_initial')]).apps
        aluno = old.get_model('grader', 'Aluno').objects.create(user_id='legacy-user')
        old.get_model('grader', 'Submissao').objects.create(
            aluno=aluno, exercise_id='week_2_dezenas', nota=8.5,
            student_code=SOLUTION, resultado_json=json.dumps(result(.85)),
        )
        try:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
            submission = Submissao.objects.get(aluno_id='legacy-user')
            self.assertEqual(submission.nota, 8.5)
            self.assertIsInstance(submission.resultado_json, dict)
            self.assertEqual(submission.resultado_json['nota'], .85)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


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
