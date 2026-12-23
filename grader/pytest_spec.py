"""Gera Pytest a partir do catálogo validado, sem executar a solução no host."""


def render(exercise):
    kind = exercise.get('tipo', 'script')
    function = exercise.get('nome_funcao')
    lines = ['# -*- coding: utf-8 -*-', 'import pytest']
    if kind == 'funcao':
        if not function or not function.isidentifier():
            raise ValueError('Nome de função inválido.')
        lines.append(f'from solution import {function}')
    lines.append('')
    for index, battery in enumerate(exercise.get('baterias', [])):
        name = battery.get('nome', f'bateria_{index + 1}')
        if not name.isidentifier():
            raise ValueError(f'Nome de bateria inválido: {name}')
        weight = battery.get('peso', 1.0)
        description = battery.get('descricao', name)
        tests = battery.get('testes', [])
        lines.append(f'@pytest.mark.bateria(nome={name!r}, peso={weight}, descricao={description!r})')
        if kind == 'script':
            cases = [(test.get('input', ''), test.get('expected', '')) for test in tests]
            lines.extend([
                f'@pytest.mark.parametrize("entrada, esperado", {cases!r})',
                f'def test_{name}(script_runner, entrada, esperado):',
                '    saida = script_runner.run("solution.py", stdin=entrada)',
                '    assert script_runner.validar_saida(saida, esperado)',
            ])
        elif kind == 'funcao':
            cases = [(test.get('args', []), test.get('expected')) for test in tests]
            lines.extend([
                f'@pytest.mark.parametrize("args, esperado", {cases!r})',
                f'def test_{name}(args, esperado):',
                f'    assert {function}(*args) == esperado',
            ])
        else:
            raise ValueError(f'Tipo inválido: {kind}')
        lines.append('')
    return '\n'.join(lines)
