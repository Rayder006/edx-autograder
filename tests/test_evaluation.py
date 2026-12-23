import docker
import pytest
from django.test import SimpleTestCase, TestCase, override_settings
from grader.catalog import exercises
from grader.evaluation import executar_avaliacao
from grader.feedback import case_feedback, readable_value
from grader.output_validation import validar_saida_script
from grader.pytest_runner import avaliar_com_pytest
from unittest.mock import patch


SOLUTION = 'n = int(input())\nprint(f"O dígito das dezenas é {(n // 10) % 10}")\n'



class EvaluatorTestCase(TestCase):
    def test_bateria_all_passed(self):
        from grader.legacy.scoring import calcular_nota_baterias
        config = {
            "tipo": "script",
            "baterias": [
                {
                    "nome": "bateria_1",
                    "descricao": "Bateria 1",
                    "peso": 0.8,
                    "testes": [{"input": "1"}, {"input": "2"}]
                }
            ]
        }
        resultados = [
            {"bateria_idx": 0, "passou": True},
            {"bateria_idx": 0, "passou": True}
        ]
        res = calcular_nota_baterias(config, resultados)
        self.assertEqual(res["nota"], 0.8)
        self.assertTrue(res["baterias"][0]["passou"])

    def test_bateria_one_failed_gets_zero(self):
        from grader.legacy.scoring import calcular_nota_baterias
        config = {
            "tipo": "script",
            "baterias": [
                {
                    "nome": "bateria_digitos",
                    "descricao": "Checando dígitos",
                    "peso": 0.8,
                    "testes": [{"input": str(i)} for i in range(7)]
                }
            ]
        }
        # 6 pass, 1 fails -> battery gets 0.0!
        resultados = [{"bateria_idx": 0, "passou": True} for _ in range(6)]
        resultados.append({"bateria_idx": 0, "passou": False})

        res = calcular_nota_baterias(config, resultados)
        self.assertEqual(res["nota"], 0.0)
        self.assertFalse(res["baterias"][0]["passou"])
        self.assertEqual(res["baterias"][0]["nota_obtida"], 0.0)

    def test_multiple_baterias_partial_success(self):
        from grader.legacy.scoring import calcular_nota_baterias
        config = {
            "tipo": "script",
            "baterias": [
                {
                    "nome": "bateria_1",
                    "descricao": "Dígito dezenas",
                    "peso": 0.8,
                    "testes": [{"input": "12"}, {"input": "23"}]
                },
                {
                    "nome": "bateria_2",
                    "descricao": "Mensagem formato",
                    "peso": 0.2,
                    "testes": [{"input": "1"}]
                }
            ]
        }
        # Battery 1 passes, Battery 2 fails
        resultados = [
            {"bateria_idx": 0, "passou": True},
            {"bateria_idx": 0, "passou": True},
            {"bateria_idx": 1, "passou": False}
        ]
        res = calcular_nota_baterias(config, resultados)
        self.assertEqual(res["nota"], 0.8)
        self.assertTrue(res["baterias"][0]["passou"])
        self.assertFalse(res["baterias"][1]["passou"])

    def test_extrair_lista_testes(self):
        from grader.legacy.scoring import extrair_lista_testes
        config = {
            "tipo": "script",
            "baterias": [
                {
                    "nome": "bat1",
                    "peso": 0.8,
                    "testes": [{"input": "10"}, {"input": "20"}]
                }
            ]
        }
        planos = extrair_lista_testes(config)
        self.assertEqual(len(planos), 2)
        self.assertEqual(planos[0]["_bateria_nome"], "bat1")
        self.assertEqual(planos[0]["_bateria_peso"], 0.8)


@pytest.mark.docker
class PytestRunnerTestCase(TestCase):
    def test_avaliar_com_pytest_script(self):
        from grader.pytest_runner import avaliar_com_pytest
        codigo_aluno = (
            "n = int(input())\n"
            "d = (n // 10) % 10\n"
            "print(f'O dígito das dezenas é {d}')\n"
        )
        res = avaliar_com_pytest(codigo_aluno, "week_2_dezenas")
        self.assertTrue(res["sucesso"])
        self.assertEqual(res["nota"], 1.0)
        self.assertTrue(len(res["baterias"]) >= 1)

    def test_avaliar_com_pytest_funcao(self):
        from grader.pytest_runner import avaliar_com_pytest
        codigo_aluno = (
            "def fizzbuzz(n):\n"
            "    if n % 3 == 0 and n % 5 == 0:\n"
            "        return 'FizzBuzz'\n"
            "    elif n % 3 == 0:\n"
            "        return 'Fizz'\n"
            "    elif n % 5 == 0:\n"
            "        return 'Buzz'\n"
            "    else:\n"
            "        return n\n"
        )
        res = avaliar_com_pytest(codigo_aluno, "week_5_fizzbuzz_funcao")
        self.assertTrue(res["sucesso"])
        self.assertEqual(res["nota"], 1.0)
        self.assertEqual(len(res["baterias"]), 4)


class OutputValidationTests(SimpleTestCase):
    def test_accents_case_prompts_and_spaces(self):
        self.assertTrue(validar_saida_script('Digite: O DIGITO  das dezenas é 4!', 'O dígito das dezenas é 4'))

    def test_multiline_currency(self):
        self.assertTrue(validar_saida_script('Olá, Ana\nFatura: R$ 1.342,52.', 'Olá, Ana\nFatura: R$ 1.342,52'))

    def test_hash_rectangles(self):
        self.assertTrue(validar_saida_script('###\n# #\n###\n', '###\n# #\n###'))
        self.assertFalse(validar_saida_script('####\n####\n', '###\n###'))

    def test_negative_sign_is_significant(self):
        self.assertFalse(validar_saida_script('2.0', '-2.0'))

    def test_whole_numbers_and_words(self):
        self.assertFalse(validar_saida_script('10', '1'))
        self.assertFalse(validar_saida_script('FizzBuzz', 'Fizz'))

    def test_historical_truncated_decimal(self):
        self.assertTrue(validar_saida_script('a raiz é 0.6666666666666666', 'a raiz é 0.666666'))

    def test_non_prime_is_not_prime(self):
        self.assertFalse(validar_saida_script('não primo', 'primo'))
        self.assertTrue(validar_saida_script('O número é primo!', 'primo'))


@pytest.mark.docker
class RunnerRegressionTests(SimpleTestCase):
    @patch('grader.pytest_runner.docker.from_env', side_effect=docker.errors.DockerException('offline'))
    def test_no_implicit_host_execution(self, from_env):
        with override_settings(**{'AUTOGRADER_ALLOW_LOCAL_FALLBACK': False}), patch('subprocess.Popen') as run:
            self.assertFalse(avaliar_com_pytest(SOLUTION, 'week_2_dezenas')['sucesso'])
        run.assert_not_called()

    def test_syntax_error_is_student_feedback(self):
        report = avaliar_com_pytest('def invalid(', 'week_5_fizzbuzz_funcao')
        self.assertTrue(report['sucesso'])
        self.assertEqual(report['nota'], 0)
        self.assertIn('sintaxe', report['erro'])

    def test_invalid_exercise_id(self):
        self.assertFalse(avaliar_com_pytest('pass', '../settings')['sucesso'])

    @patch('grader.pytest_runner.docker.from_env', side_effect=docker.errors.DockerException('offline'))
    @override_settings(DEBUG=True)
    def test_explicit_development_fallback(self, from_env):
        with override_settings(**{'AUTOGRADER_ALLOW_LOCAL_FALLBACK': True}):
            report = avaliar_com_pytest(SOLUTION, 'week_2_dezenas')
        self.assertTrue(report['sucesso'])
        self.assertEqual(report['nota'], 1)

    def test_missing_function_has_collection_feedback(self):
        report = avaliar_com_pytest('def another_function(): return 1', 'week_5_fizzbuzz_funcao')
        self.assertTrue(report['sucesso'])
        self.assertEqual(report['nota'], 0)
        self.assertTrue(report['detalhes'])
        self.assertIn('ImportError', report['detalhes'][0]['erro'])

    def test_system_exit_failure_cannot_pass_script(self):
        report = avaliar_com_pytest('import sys\nprint("O dígito das dezenas é 0")\nsys.exit(1)', 'week_2_dezenas')
        self.assertTrue(report['sucesso'])
        self.assertEqual(report['nota'], 0)

    def test_rectangle_solution_is_accepted(self):
        code = 'w=int(input())\nh=int(input())\nfor _ in range(h): print("#" * w)\n'
        self.assertEqual(avaliar_com_pytest(code, 'week_7_retangulo_cheio')['nota'], 1)

    def test_fizz_partial_battery_score(self):
        code = 'n=int(input())\nprint("Fizz" if n > 0 and n % 3 == 0 else n)\n'
        report = avaliar_com_pytest(code, 'week_3_fizz')
        self.assertEqual(report['nota'], .8)

    def test_constant_non_prime_does_not_receive_full_score(self):
        report = avaliar_com_pytest('input()\nprint("não primo")\n', 'week_4_primalidade')
        self.assertEqual(report['nota'], .5)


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


@pytest.mark.docker
@override_settings(AUTOGRADER_ENGINE='docker')
class LegacyCompatibilityTests(SimpleTestCase):
    def test_script_uses_the_same_toml_batteries(self):
        config = exercises()['week_3_fizz']
        code = 'n=int(input())\nprint("Fizz" if n > 0 and n % 3 == 0 else n)\n'
        self.assertEqual(executar_avaliacao(code, config['id'], config)['nota'], .8)

    def test_function_uses_the_same_toml_expected_values(self):
        config = exercises()['week_5_maximo_2']
        code = 'def maximo(a,b): return a if a>b else b\n'
        self.assertEqual(executar_avaliacao(code, config['id'], config)['nota'], 1)
