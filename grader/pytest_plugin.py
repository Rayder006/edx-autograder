# -*- coding: utf-8 -*-
import pytest
import json
import os
import sys
import subprocess
import re

from output_validation import validar_saida_script
from feedback import readable_value, readable_error

class ScriptRunner:
    def __init__(self):
        self.output = ''
        self.execution_error = False

    def run(self, script_path="solution.py", stdin=""):
        self.output = ''
        self.execution_error = False
        # Cada caso recebe um processo novo: sys.exit(1), exceções e alterações
        # em globais do aluno não contaminam o Pytest nem os casos seguintes.
        wrapper = (
            'import builtins, runpy, sys\n'
            'original_input = builtins.input\n'
            'builtins.input = lambda prompt="": original_input()\n'
            'runpy.run_path(sys.argv[1], run_name="__main__")\n'
        )
        try:
            result = subprocess.run(
                [sys.executable, '-c', wrapper, script_path], input=stdin,
                capture_output=True, text=True, timeout=30,
            )
        except subprocess.TimeoutExpired:
            self.execution_error = True
            raise AssertionError('Tempo limite excedido neste caso de teste (30 segundos).') from None
        self.output = result.stdout
        if result.returncode:
            self.execution_error = True
            raise AssertionError(readable_error(result.stderr) or f'Programa terminou com código {result.returncode}.')
        return result.stdout

    def validar_saida(self, saida_aluno, esperado):
        return validar_saida_script(saida_aluno, esperado)

@pytest.fixture
def script_runner():
    return ScriptRunner()

_test_outcomes = []
_collection_errors = []
_current_item = None
_expected_counts = {}


def pytest_collection_finish(session):
    for item in session.items:
        marker = item.get_closest_marker('bateria')
        name = marker.kwargs.get('nome', item.name) if marker else 'default'
        _expected_counts[name] = _expected_counts.get(name, 0) + 1


def pytest_runtest_setup(item):
    global _current_item
    _current_item = item
    item._autograder_comparison = None


@pytest.hookimpl(tryfirst=True)
def pytest_assertrepr_compare(config, op, left, right):
    # Captura os valores já calculados pelo teste: nunca chama a função do
    # aluno novamente só para produzir feedback (ela pode ter efeitos colaterais).
    if op == '==' and _current_item is not None:
        _current_item._autograder_comparison = (right, left)


def pytest_configure(config):
    config.addinivalue_line('markers', 'bateria(nome, peso, descricao): grupo de testes com pontuação tudo-ou-nada')


def pytest_collectreport(report):
    if report.failed:
        crash = getattr(report.longrepr, 'reprcrash', None)
        messages = re.findall(
            r'\b(?:[A-Za-z_]+Error|SystemExit|KeyboardInterrupt):[^\n]*',
            str(report.longrepr),
        )
        message = crash.message if crash else (
            messages[-1] if messages else 'Confira as funções e os imports solicitados no exercício.'
        )
        _collection_errors.append('Não foi possível carregar sua solução.\n' + (
            message.replace('/app/', '')
        ))

def _case_error(report, call):
    if not report.failed:
        return ''
    if not call.excinfo:
        return 'Não foi possível executar este caso de teste.'
    error = call.excinfo.value
    message = readable_error(error)
    return message if isinstance(error, AssertionError) else f'{type(error).__name__}: {message}'


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()

    if report.when == "call" or (report.when == "setup" and report.failed):
        bateria_marker = item.get_closest_marker("bateria")
        if bateria_marker:
            bat_nome = bateria_marker.kwargs.get("nome", item.name)
            bat_peso = bateria_marker.kwargs.get("peso", 1.0)
            bat_desc = bateria_marker.kwargs.get("descricao", bat_nome)
        else:
            bat_nome = "default"
            bat_peso = 1.0
            bat_desc = "Default Battery"

        params = item.callspec.params if hasattr(item, 'callspec') else {}
        test_desc = bat_desc
        for name, label in [('entrada', 'Entrada'), ('args', 'Argumentos')]:
            if name in params:
                test_desc += ' — ' + label + ': ' + readable_value(params[name])[:160]

        case = {
            "nome_teste": item.name,
            "descricao": test_desc,
            "bateria_nome": bat_nome,
            "bateria_peso": bat_peso,
            "bateria_desc": bat_desc,
            "passou": report.passed,
            "erro": _case_error(report, call)
        }
        comparison = getattr(item, '_autograder_comparison', None)
        script = item.funcargs.get('script_runner')
        if script is not None and 'esperado' in params:
            comparison = (params['esperado'], script.output)
        if comparison is not None:
            expected, actual = comparison
            case['esperado'] = readable_value(expected)
            case['saida_aluno'] = readable_value(actual)
            if call.excinfo and isinstance(call.excinfo.value, AssertionError):
                # Uma diferença de resposta não é um erro de execução. Já um
                # programa que termina com erro mantém a explicação explícita.
                if script is None or not script.execution_error:
                    case['erro'] = ''
        elif report.failed and 'esperado' in params:
            case['esperado'] = readable_value(params['esperado'])
            case['saida_aluno'] = '(não foi possível obter um resultado)'
        _test_outcomes.append(case)

def pytest_sessionfinish(session, exitstatus):
    baterias_map = {}
    for res in _test_outcomes:
        bat_nome = res["bateria_nome"]
        if bat_nome not in baterias_map:
            baterias_map[bat_nome] = {
                "nome": bat_nome,
                "descricao": res["bateria_desc"],
                "peso": res["bateria_peso"],
                "testes": []
            }
        baterias_map[bat_nome]["testes"].append(res)

    soma_pesos = 0.0
    nota_acumulada = 0.0
    baterias_final = []

    for bat_nome, bat_info in baterias_map.items():
        peso = bat_info["peso"]
        soma_pesos += peso
        todos_passaram = (
            len(bat_info["testes"]) == _expected_counts.get(bat_nome, 0)
            and all(t["passou"] for t in bat_info["testes"]) and exitstatus in (0, 1)
        )
        nota_obtida = peso if todos_passaram else 0.0
        nota_acumulada += nota_obtida

        baterias_final.append({
            "nome": bat_nome,
            "descricao": bat_info["descricao"],
            "peso": peso,
            "passou": todos_passaram,
            "nota_obtida": round(nota_obtida, 4),
            "testes": bat_info["testes"]
        })

    if soma_pesos > 1.0:
        nota_final = round(nota_acumulada / soma_pesos, 4)
    else:
        nota_final = round(nota_acumulada, 4)

    nota_final = max(0.0, min(1.0, nota_final))

    if _collection_errors:
        _test_outcomes.append({
            'nome_teste': 'importacao', 'descricao': 'Carregamento da solução',
            'passou': False, 'erro': '\n'.join(_collection_errors)[-8000:],
        })

    report_data = {
        "sucesso": bool(_test_outcomes) and exitstatus in (0, 1, 2),
        "nota": nota_final,
        "baterias": baterias_final,
        "detalhes": _test_outcomes
    }
    if not report_data['sucesso']:
        report_data['erro'] = 'O Pytest não conseguiu executar os testes configurados.'

    results_path = os.environ.get("AUTOGRADER_RESULTS_PATH", "results.json")
    with open(results_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2, ensure_ascii=False)
