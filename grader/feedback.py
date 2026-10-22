"""Texto de feedback compartilhado pelo avaliador e pela interface."""
import pprint


def readable_value(value):
    if value is None:
        return 'None (nenhum valor retornado)'
    if isinstance(value, str):
        text = value if value else '(nenhuma saída)'
    else:
        text = pprint.pformat(value, width=80, sort_dicts=False)
    return text[:8000] + ('\n[saída truncada]' if len(text) > 8000 else '')


def readable_error(error):
    text = str(error).strip()
    if text.startswith('Traceback (most recent call last):'):
        # Mostra a exceção do aluno, não o wrapper de execução do corretor.
        text = text.splitlines()[-1]
    return text[:4000]


def case_feedback(case):
    lines = []
    if 'esperado' in case:
        lines.append('Resposta esperada: ' + readable_value(case['esperado']))
    if 'saida_aluno' in case:
        lines.append('Resposta obtida: ' + readable_value(case['saida_aluno']))
    if case.get('erro'):
        lines.append('Erro de execução: ' + readable_error(case['erro']))
    return '\n'.join(lines)
