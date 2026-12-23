"""Catálogo de exercícios da USP: TOML, sem executar código de testes."""
import json
import keyword
import math
from pathlib import Path
import re
import tomllib

from django.conf import settings


IDENTIFIER = re.compile(r'[A-Za-z0-9_]+\Z')
ALIAS = re.compile(r'(?!exercises(?:/|$)|avaliacao(?:/|$)|test-launcher(?:/|$))[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\Z')


class CatalogError(ValueError):
    pass


def _fields(value, allowed, location):
    if not isinstance(value, dict):
        raise CatalogError(f'{location}: use uma tabela TOML.')
    unknown = value.keys() - allowed
    if unknown:
        raise CatalogError(f'{location}: campos desconhecidos: {", ".join(sorted(unknown))}.')


def _weight(value, location):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 1:
        raise CatalogError(f'{location}: peso deve ser um número maior que 0 e até 1.')
    return float(value)


def _cases(cases, kind, location, *, individual=False):
    if not isinstance(cases, list) or not cases:
        raise CatalogError(f'{location}: informe pelo menos um caso.')
    result = []
    for index, case in enumerate(cases, 1):
        label = f'{location}, caso {index}'
        _fields(case, {'input', 'args', 'expected', 'expected_none', 'description', 'weight'}, label)
        if ('expected' in case) == bool(case.get('expected_none')) or ('expected_none' in case and case['expected_none'] is not True):
            raise CatalogError(f'{label}: informe expected ou expected_none = true.')
        if kind == 'script' and (not isinstance(case.get('input', ''), str) or 'args' in case or 'expected_none' in case or not isinstance(case.get('expected'), str)):
            raise CatalogError(f'{label}: script exige input/expected textuais, sem args.')
        if kind == 'funcao' and (not isinstance(case.get('args', []), list) or 'input' in case):
            raise CatalogError(f'{label}: função exige args como lista, sem input.')
        expected = case.get('expected')
        try:
            json.dumps([case.get('args', []), expected], allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise CatalogError(f'{label}: use apenas valores JSON finitos nos argumentos e retorno.') from exc
        description = case.get('description', f'Caso {index}')
        if not isinstance(description, str) or not description.strip():
            raise CatalogError(f'{label}: descrição inválida.')
        parsed = {'expected': expected, 'descricao': description}
        parsed['input' if kind == 'script' else 'args'] = case.get('input', '') if kind == 'script' else case.get('args', [])
        if individual:
            parsed['peso'] = _weight(case.get('weight', 1.0 if len(cases) == 1 else None), label)
        elif 'weight' in case:
            raise CatalogError(f'{label}: o peso pertence ao grupo; retire weight do caso.')
        result.append(parsed)
    return result


def parse_exercise(identifier, raw):
    if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
        raise CatalogError(f'Identificador inválido: {identifier!r}.')
    _fields(raw, {'title', 'aliases', 'type', 'function', 'groups', 'cases'}, identifier)
    kind = raw.get('type', 'script')
    if kind not in ('script', 'function'):
        raise CatalogError(f'{identifier}: type deve ser script ou function.')
    function = raw.get('function')
    if kind == 'function' and (not isinstance(function, str) or not function.isidentifier() or keyword.iskeyword(function)):
        raise CatalogError(f'{identifier}: nome de função inválido.')
    if kind == 'script' and function is not None:
        raise CatalogError(f'{identifier}: script não deve declarar function.')
    kind = 'funcao' if kind == 'function' else kind
    title = raw.get('title', re.sub(r'^week_\d+_', '', identifier).replace('_', ' ').title())
    aliases = raw.get('aliases', [])
    if not isinstance(title, str) or not title.strip():
        raise CatalogError(f'{identifier}: título inválido.')
    if not isinstance(aliases, list) or any(not isinstance(a, str) or not ALIAS.fullmatch(a) for a in aliases):
        raise CatalogError(f'{identifier}: aliases devem ser caminhos relativos seguros, sem barra final.')
    if len(aliases) != len(set(aliases)):
        raise CatalogError(f'{identifier}: alias repetido.')
    if ('groups' in raw) == ('cases' in raw):
        raise CatalogError(f'{identifier}: informe groups ou cases, exclusivamente.')
    groups = _groups(raw, kind, identifier)
    if not math.isclose(sum(g['peso'] for g in groups), 1.0, rel_tol=0, abs_tol=1e-9):
        raise CatalogError(f'{identifier}: a soma dos pesos deve ser 1 (100%).')
    return {'id': identifier, 'title': title, 'aliases': aliases, 'tipo': kind,
            'nome_funcao': function, 'baterias': groups}


def _groups(raw, kind, identifier):
    if 'cases' in raw:
        cases = _cases(raw['cases'], kind, identifier, individual=True)
        return [{'nome': f'caso_{i}', 'descricao': case['descricao'], 'peso': case.pop('peso'), 'testes': [case]}
                for i, case in enumerate(cases, 1)]
    groups = raw['groups']
    if not isinstance(groups, list) or not groups:
        raise CatalogError(f'{identifier}: informe pelo menos um grupo.')
    result, names = [], set()
    for index, group in enumerate(groups, 1):
        location = f'{identifier}, grupo {index}'
        _fields(group, {'name', 'description', 'weight', 'cases'}, location)
        name = group.get('name', f'grupo_{index}')
        if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name) or name in names:
            raise CatalogError(f'{location}: nome de grupo inválido ou repetido.')
        names.add(name)
        description = group.get('description', name)
        if not isinstance(description, str) or not description.strip():
            raise CatalogError(f'{location}: descrição inválida.')
        result.append({'nome': name, 'descricao': description,
                       'peso': _weight(group.get('weight', 1.0 if len(groups) == 1 else None), location),
                       'testes': _cases(group.get('cases'), kind, location)})
    return result


def exercises():
    directory = Path(settings.AUTOGRADER_EXERCISES_DIR)
    if not directory.is_dir():
        raise CatalogError(f'Diretório de exercícios não encontrado: {directory}.')
    catalog, aliases = {}, {}
    for path in sorted(directory.glob('*.toml')):
        try:
            item = parse_exercise(path.stem, tomllib.loads(path.read_text(encoding='utf-8')))
        except (OSError, ValueError) as exc:
            raise CatalogError(f'{path.name}: {exc}') from exc
        for alias in item['aliases']:
            if alias in aliases:
                raise CatalogError(f'Alias {alias!r} repetido em {aliases[alias]} e {path.stem}.')
            aliases[alias] = path.stem
        catalog[path.stem] = item
    if not catalog:
        raise CatalogError('O catálogo não contém exercícios TOML.')
    return catalog


def resolve_alias(alias, catalog):
    return next((key for key, item in catalog.items() if alias in item['aliases']), None)
