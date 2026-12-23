import copy
import io
import json
import pytest
import requests
import tempfile
from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings
from grader.catalog import CatalogError, exercises, parse_exercise
from grader.pytest_runner import avaliar_com_pytest
from grader.pytest_spec import render
from pathlib import Path
from requests_oauthlib import OAuth1


class CatalogTests(SimpleTestCase):
    def test_usp_specs_preserve_all_cases_and_weights(self):
        import ast
        import hashlib
        from grader.catalog import exercises
        from grader.pytest_spec import render
        baseline = json.loads((settings.BASE_DIR / 'tests/fixtures/usp_baseline.json').read_text())
        catalog = exercises()
        for identifier, expected in baseline['pytest_ast_sha256'].items():
            with self.subTest(exercise=identifier):
                syntax = ast.dump(ast.parse(render(catalog[identifier])), include_attributes=False)
                digest = hashlib.sha256(syntax.encode()).hexdigest()
                self.assertEqual(digest, expected)
        aliases = {alias.removeprefix('introcomp2024/'): key for key, exercise in catalog.items()
                   for alias in exercise['aliases']}
        self.assertEqual(aliases, baseline['aliases'])

    def test_seconds_and_digit_sum_expected_results(self):
        from grader.catalog import exercises
        catalog = exercises()
        for battery in catalog['week_4_soma_digitos']['baterias']:
            for case in battery['testes']:
                self.assertEqual(int(case['expected']), sum(map(int, case['input'].strip())))
        for battery in catalog['week_2_segundos']['baterias']:
            for case in battery['testes']:
                days, remainder = divmod(int(case['input']), 86400)
                hours, remainder = divmod(remainder, 3600)
                minutes, seconds = divmod(remainder, 60)
                self.assertEqual(case['expected'], f'{days} dias, {hours} horas, {minutes} minutos e {seconds} segundos.')


SIMPLE = {'type': 'script', 'cases': [{'input': '1\n', 'expected': '2\n'}]}


class AuthoringTests(SimpleTestCase):
    def test_single_case_needs_no_weight(self):
        exercise = parse_exercise('dobro', SIMPLE)
        self.assertEqual(exercise['baterias'][0]['peso'], 1)
        self.assertIn('script_runner', render(exercise))

    def test_function_without_return_can_be_expected(self):
        exercise = parse_exercise('sem_retorno', {
            'type': 'function', 'function': 'f', 'cases': [{'args': [], 'expected_none': True}],
        })
        self.assertIn('([], None)', render(exercise))

    def test_ambiguous_scoring_and_invalid_inputs_are_rejected(self):
        invalid = [
            {**SIMPLE, 'typo': 1},
            {**SIMPLE, 'cases': []},
            {**SIMPLE, 'cases': [{'input': '1', 'expected': '2', 'weight': .8}]},
            {**SIMPLE, 'cases': [{'input': '1', 'expected': '2', 'weight': True}]},
            {**SIMPLE, 'groups': []},
            {**SIMPLE, 'aliases': ['../bad']},
            {**SIMPLE, 'aliases': ['avaliacao']},
            {**SIMPLE, 'aliases': ['exercises/dobro']},
            {**SIMPLE, 'cases': [{'input': 1, 'expected': '2'}]},
            {'type': 'function', 'function': 'import', 'cases': [{'args': [], 'expected': 2}]},
            {'type': 'function', 'function': 'f', 'cases': [{'args': [], 'expected': float('nan')}]},
            {'groups': [{'weight': 1, 'cases': [{'expected': 'x', 'weight': 1}]}]},
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(CatalogError):
                parse_exercise('exercicio', value)
        with self.assertRaises(CatalogError):
            parse_exercise('../outside', SIMPLE)

    def test_duplicate_aliases_fail_with_the_source_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            text = 'aliases = ["curso/teste"]\ncases = [{input = "1", expected = "2"}]\n'
            (root / 'um.toml').write_text(text)
            (root / 'dois.toml').write_text(text)
            with override_settings(AUTOGRADER_EXERCISES_DIR=root), self.assertRaisesMessage(CatalogError, 'repetido'):
                exercises()

    def test_command_generates_preview_without_writing_files(self):
        output = io.StringIO()
        call_command('check_exercises', exercise='week_5_maximo_2', show=True, stdout=output)
        compile(output.getvalue(), 'preview.py', 'exec')
        self.assertIn('from solution import maximo', output.getvalue())
        with self.assertRaises(CommandError):
            call_command('check_exercises', show=True, stdout=io.StringIO())


class DynamicRoutesTests(TestCase):
    def post_launch(self, path, **extra):
        payload = {'user_id': 'catalog-user', 'resource_link_id': 'component', **extra}
        prepared = requests.Request('POST', 'http://testserver' + path, data=payload,
                                    auth=OAuth1('catalog-key', 'catalog-secret', signature_type='body')).prepare()
        with override_settings(LTI_PASSPORTS={'catalog-key': 'catalog-secret'}):
            return self.client.post(path, prepared.body, content_type='application/x-www-form-urlencoded')

    def test_all_usp_aliases_accept_signed_post_with_and_without_slash(self):
        baseline = json.loads((settings.BASE_DIR / 'tests/fixtures/usp_baseline.json').read_text())
        for alias, identifier in baseline['aliases'].items():
            for suffix in ('', '/'):
                with self.subTest(alias=alias, suffix=suffix):
                    response = self.post_launch('/lti/introcomp2024/' + alias + suffix)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.context['exercise_id'], identifier)
                    self.assertNotIn('Location', response.headers)

    def test_new_file_is_available_without_reloading_urls(self):
        with tempfile.TemporaryDirectory() as temporary, override_settings(AUTOGRADER_EXERCISES_DIR=temporary):
            root = Path(temporary)
            (root / 'primeiro.toml').write_text('cases = [{input = "", expected = "1"}]\n')
            self.assertEqual(self.post_launch('/lti/exercises/primeiro/').status_code, 200)
            (root / 'novo.toml').write_text(
                'title = "Novo exercício"\naliases = ["curso/novo"]\ncases = [{input = "", expected = "2"}]\n')
            for path in ('/lti/exercises/novo', '/lti/exercises/novo/', '/lti/curso/novo/'):
                response = self.post_launch(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['exercise_name'], 'Novo exercício')
            self.assertEqual(self.post_launch('/lti/exercises/ausente/').status_code, 400)
            self.assertEqual(self.post_launch('/lti/curso/ausente/').status_code, 404)
            (root / 'novo.toml').write_text('cases = [')
            self.assertEqual(self.post_launch('/lti/exercises/novo/').status_code, 503)


@pytest.mark.docker
class ScoringModesTests(SimpleTestCase):
    def test_individual_cases_and_all_or_nothing_groups(self):
        cases = [
            {'input': '1\n', 'expected': '2', 'weight': .25},
            {'input': '2\n', 'expected': '4', 'weight': .75},
        ]
        individual = parse_exercise('dobro', {'cases': cases})
        grouped = parse_exercise('dobro', {'groups': [{'weight': 1, 'cases': [
            {k: v for k, v in c.items() if k != 'weight'} for c in copy.deepcopy(cases)
        ]}]})
        code = 'input()\nprint(2)\n'
        self.assertEqual(avaliar_com_pytest(code, 'dobro', individual)['nota'], .25)
        self.assertEqual(avaliar_com_pytest(code, 'dobro', grouped)['nota'], 0)

    def test_function_cases_receive_individual_weights(self):
        exercise = parse_exercise('funcao', {
            'type': 'function', 'function': 'f',
            'cases': [{'args': [1], 'expected': 1, 'weight': .4},
                      {'args': [2], 'expected': 2, 'weight': .6}],
        })
        self.assertEqual(avaliar_com_pytest('def f(n): return 1', 'funcao', exercise)['nota'], .4)
