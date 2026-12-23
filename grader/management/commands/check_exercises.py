"""Validação/inspeção do catálogo sem banco, Docker ou execução da solução."""
from django.core.management.base import BaseCommand, CommandError
from grader.catalog import exercises
from grader.pytest_spec import render


class Command(BaseCommand):
    help = 'Valida TOML/pesos/aliases e gera Pytest em memória; --show imprime um exercício.'

    def add_arguments(self, parser):
        parser.add_argument('--exercise', help='Identificador do exercício.')
        parser.add_argument('--show', action='store_true', help='Mostra o Pytest gerado, sem criar arquivos.')

    def handle(self, *args, **options):
        if options['show'] and not options['exercise']:
            raise CommandError('--show exige --exercise.')
        try:
            catalog = exercises()
            identifier = options['exercise']
            if identifier and identifier not in catalog:
                raise ValueError(f'Exercício não encontrado: {identifier}.')
            selected = {identifier: catalog[identifier]} if identifier else catalog
            cases = 0
            for identifier, exercise in selected.items():
                source = render(exercise)
                compile(source, f'test_{identifier}.py', 'exec')
                cases += sum(len(group['testes']) for group in exercise['baterias'])
                if options['show']:
                    self.stdout.write(source)
        except (OSError, ValueError, SyntaxError) as exc:
            raise CommandError(f'Catálogo inválido: {exc}') from exc
        if not options['show']:
            self.stdout.write(self.style.SUCCESS(f'{len(selected)} exercícios / {cases} casos válidos.'))
