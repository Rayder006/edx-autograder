"""Executa uma especificação Pytest gerada em sandbox Docker."""
from pathlib import Path
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from django.conf import settings
import docker

from .catalog import CatalogError, IDENTIFIER, exercises
from .docker_runtime import host_path, runner_user
from .pytest_spec import render

logger = logging.getLogger(__name__)
SUPPORT = Path(__file__).resolve().parent


def avaliar_com_pytest(codigo_aluno, exercise_id, config_exercicio=None):
    if not isinstance(exercise_id, str) or not IDENTIFIER.fullmatch(exercise_id):
        return _error('Identificador de exercício inválido.')
    try:
        config = config_exercicio or exercises().get(exercise_id)
        if config is None:
            return _error('Exercício não configurado.')
        source = render(config)
        compile(source, 'test_spec.py', 'exec')
    except (CatalogError, OSError, ValueError, SyntaxError):
        logger.exception('Configuração de testes inválida para %s.', exercise_id)
        return _error('A configuração deste exercício está inválida. Avise o professor.')
    try:
        compile(codigo_aluno, 'solution.py', 'exec')
    except (SyntaxError, ValueError) as exc:
        return _student_error(f'Erro de sintaxe: {exc}')
    base = settings.AUTOGRADER_TMP_DIR
    if base:
        os.makedirs(base, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as directory:
        result_path = _prepare(Path(directory), codigo_aluno, source)
        failure = _execute(directory, result_path)
        return failure if failure is not None else _read_result(result_path)


def _prepare(directory, code, source):
    (directory / 'solution.py').write_text(code, encoding='utf-8')
    (directory / 'test_spec.py').write_text(source, encoding='utf-8')
    shutil.copyfile(SUPPORT / 'pytest_plugin.py', directory / 'conftest.py')
    for filename in ('feedback.py', 'output_validation.py'):
        shutil.copyfile(SUPPORT / filename, directory / filename)
    (directory / 'results').mkdir()
    return directory / 'results' / 'results.json'


def _container_options(directory):
    return dict(
        image=settings.AUTOGRADER_RUNNER_IMAGE,
        command=['timeout', '--signal=KILL', '35s', 'python', '-m', 'pytest',
                 '/app/test_spec.py', '--tb=short', '-p', 'no:cacheprovider'],
        volumes={host_path(directory): {'bind': '/app', 'mode': 'ro'},
                 host_path(os.path.join(directory, 'results')): {'bind': '/result', 'mode': 'rw'}},
        working_dir='/app', user=runner_user(directory, (os.path.join(directory, 'results'),)),
        network_disabled=True, mem_limit='128m', pids_limit=64, nano_cpus=1_000_000_000,
        read_only=True, tmpfs={'/tmp': 'rw,nosuid,size=32m'}, cap_drop=['ALL'],
        security_opt=['no-new-privileges:true'], labels={'edx-autograder.role': 'evaluation'},
        environment={'AUTOGRADER_RESULTS_PATH': '/result/results.json',
                     'PYTHONDONTWRITEBYTECODE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'},
        detach=True, stdout=True, stderr=True,
    )


def _wait(container):
    deadline = time.monotonic() + 30
    while True:
        container.reload()
        if container.status != 'running':
            break
        if time.monotonic() >= deadline:
            return _student_error('Tempo limite de execução excedido (30 segundos). Verifique se há um loop infinito.')
        time.sleep(.2)
    state = container.attrs.get('State', {})
    if state.get('OOMKilled'):
        return _student_error('Limite de memória excedido (128 MB).')
    if state.get('ExitCode') in (124, 137):
        return _student_error('Tempo limite de execução excedido.')
    if state.get('ExitCode') not in (0, 1, 2):
        logger.error('Avaliador terminou com código %s.', state.get('ExitCode'))
        return _error('Falha na execução do Pytest. Avise o professor.')
    return None


def _execute(directory, result_path):
    client, container = None, None
    started = False
    try:
        client = docker.from_env(timeout=5)
        client.ping()
        container = client.containers.run(**_container_options(directory))
        started = True
        return _wait(container)
    except Exception:
        logger.exception('Falha ao executar avaliador Docker.')
        # Só há fallback antes de iniciar o código. Nunca reexecutar uma solução
        # que já consumiu recursos ou produziu efeitos dentro de um container.
        if not (settings.DEBUG and settings.AUTOGRADER_ALLOW_LOCAL_FALLBACK) or started:
            return _error('O ambiente Docker do corretor não está disponível. Avise o professor e tente novamente mais tarde.')
        return _local(directory, result_path)
    finally:
        if container is not None:
            try:
                container.remove(force=True)
            except docker.errors.DockerException:
                logger.exception('Não foi possível remover o container de avaliação.')
        if client is not None:
            client.close()


def _local(directory, result_path):
    command = [sys.executable, '-m', 'pytest', 'test_spec.py', '--tb=short', '-p', 'no:cacheprovider']
    with subprocess.Popen(
        command, cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True,
        env={**os.environ, 'AUTOGRADER_RESULTS_PATH': str(result_path),
             'PYTHONDONTWRITEBYTECODE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'},
    ) as process:
        try:
            process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            return _student_error('Tempo limite de execução excedido (30 segundos).')
    return None


def _read_result(path):
    try:
        result = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(result, dict) or isinstance(result.get('nota'), bool)
                or not isinstance(result.get('nota'), (int, float)) or not 0 <= result['nota'] <= 1
                or not isinstance(result.get('detalhes'), list)):
            raise ValueError('Relatório inválido.')
        return result
    except (OSError, ValueError):
        logger.exception('Pytest não produziu um relatório válido.')
        return _error('Falha na geração do relatório de resultados pelo Pytest. Avise o professor.')


def _error(message):
    return {'sucesso': False, 'nota': 0.0, 'erro': message, 'baterias': [], 'detalhes': []}


def _student_error(message):
    return {'sucesso': True, 'nota': 0.0, 'erro': message, 'baterias': [],
            'detalhes': [{'nome_teste': 'execucao', 'descricao': 'Execução da solução',
                          'passou': False, 'erro': message}]}
