import io
import os
import subprocess
import tempfile
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings
from grader.models import Aluno
from pathlib import Path
from unittest.mock import patch
from django.core.exceptions import ImproperlyConfigured
from config.settings import postgresql_database


ROOT = Path(__file__).resolve().parent.parent

KEY, SECRET = 'infrastructure-key', 'infrastructure-secret'

def report(score):
    return {'sucesso': True, 'nota': score, 'baterias': [], 'detalhes': []}


class PostgreSQLConfigurationTests(SimpleTestCase):
    def test_missing_configuration_has_an_actionable_error(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'PostgreSQL é obrigatório') as error:
            postgresql_database({})
        for name in ('POSTGRES_DB', 'POSTGRES_USER', 'POSTGRES_PASSWORD'):
            self.assertIn(name, str(error.exception))

    def test_each_required_credential_is_checked(self):
        values = {'POSTGRES_DB': 'grader', 'POSTGRES_USER': 'grader', 'POSTGRES_PASSWORD': 'test-password'}
        for name in values:
            with self.subTest(missing=name), self.assertRaisesMessage(ImproperlyConfigured, name):
                postgresql_database({key: value for key, value in values.items() if key != name})
        database = postgresql_database(values)
        self.assertEqual(database['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(database['HOST'], 'localhost')
        self.assertIs(database['CONN_HEALTH_CHECKS'], True)

    def test_postgresql_url_takes_precedence(self):
        database = postgresql_database({
            'DATABASE_URL': 'postgresql://url-user:url-secret@db:5433/url-db',
            'POSTGRES_DB': 'ignored',
        })
        self.assertEqual((database['NAME'], database['USER'], database['HOST'], database['PORT']),
                         ('url-db', 'url-user', 'db', 5433))
        self.assertEqual(database['CONN_MAX_AGE'], 600)

    def test_other_database_urls_are_rejected_without_exposing_passwords(self):
        for url in ('sqlite:///:memory:', 'mysql://user:private-password@db/grader',
                    'unknown://user:private-password@db/grader'):
            with self.subTest(url=url), self.assertRaises(ImproperlyConfigured) as error:
                postgresql_database({'DATABASE_URL': url})
            self.assertNotIn('private-password', str(error.exception))
            self.assertIn('PostgreSQL', str(error.exception))

    def test_postgresql_url_requires_a_database_name(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'PostgreSQL'):
            postgresql_database({'DATABASE_URL': 'postgresql://user:secret@db/'})


class InstallationTests(SimpleTestCase):
    def wrapper(self, *args, configured_uid='', old_compose=False, old_environment=False, tmp_override=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        env_file = directory / 'test.env'
        env_file.write_text('UNTRUSTED=$(touch should-never-exist)\n')
        docker = directory / 'docker'
        docker.write_text('''#!/bin/sh
case "$*" in
    'compose version') exit 0 ;;
    'compose config --help')
        if [ "$TEST_OLD_ENVIRONMENT" = 1 ]; then echo old; else echo --environment; fi
        exit 0 ;;
    *'config --environment')
        printf '%s\\n' "AUTOGRADER_WEB_UID=$TEST_CONFIGURED_UID" "AUTOGRADER_DOCKER_GID=987" "AUTOGRADER_TMP_DIR_HOST=$TEST_TMP_DIR"
        exit 0 ;;
    'compose up --help')
        if [ "$TEST_OLD_COMPOSE" = 1 ]; then echo old; else echo --wait-timeout; fi
        exit 0 ;;
    *) printf '%s\\n' "runtime=$AUTOGRADER_WEB_UID:$AUTOGRADER_WEB_GID socket_group=$AUTOGRADER_DOCKER_GID" ;;
esac
''')
        docker.chmod(0o755)
        fake_id = directory / 'id'
        fake_id.write_text('#!/bin/sh\nif [ "$1" = -u ]; then echo 1005; else echo 1006; fi\n')
        fake_id.chmod(0o755)
        completed = subprocess.run(
            ['sh', str(ROOT / 'tools/compose.sh'), *args], cwd=directory,
            capture_output=True, text=True,
            env={**os.environ, 'PATH': str(directory) + os.pathsep + os.environ['PATH'],
                 'ENV_FILE': str(env_file), 'TEST_CONFIGURED_UID': configured_uid,
                 'TEST_TMP_DIR': str(tmp_override or directory / 'grading'),
                 'TEST_OLD_COMPOSE': '1' if old_compose else '0',
                 'TEST_OLD_ENVIRONMENT': '1' if old_environment else '0'},
        )
        self.assertFalse((directory / 'should-never-exist').exists())
        return completed, directory

    def test_compose_uses_service_uid_and_socket_group_without_sourcing_env(self):
        completed, directory = self.wrapper('up', '-d', 'web')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn('runtime=1005:1006 socket_group=987', completed.stdout)
        self.assertTrue((directory / 'grading').is_dir())

    def test_compose_rejects_root_instead_of_creating_root_owned_files(self):
        completed, directory = self.wrapper('up', configured_uid='0')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('Não execute a instalação como root', completed.stderr)
        self.assertFalse((directory / 'grading').exists())

    def test_compose_rejects_another_users_uid(self):
        completed, directory = self.wrapper('up', configured_uid='1007')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('mesmo UID/GID', completed.stderr)

    def test_old_compose_has_actionable_error(self):
        completed, directory = self.wrapper('up', old_compose=True)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('v2.28+', completed.stderr)

    def test_missing_environment_flag_has_actionable_error(self):
        completed, directory = self.wrapper('up', old_environment=True)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('v2.28+', completed.stderr)
        self.assertFalse((directory / 'grading').exists())

    def test_compose_refuses_broad_or_relative_temp_directory(self):
        for path in ['/tmp', 'relative-folder']:
            completed, directory = self.wrapper('up', tmp_override=path)
            self.assertNotEqual(completed.returncode, 0)

    def test_venv_failure_is_not_reported_as_success(self):
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                ['make', '-f', str(ROOT / 'Makefile'), 'venv', 'HOST_PYTHON=false'],
                cwd=directory, capture_output=True, text=True,
            )
        self.assertNotEqual(completed.returncode, 0)
        self.assertNotIn('Ambiente virtual criado!', completed.stdout)

    def test_missing_env_is_not_created(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / 'missing.env'
            completed = subprocess.run(
                ['make', 'setup-env', f'ENV_FILE={missing}'],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertFalse(missing.exists())

    def test_compose_wrapper_shell_syntax(self):
        subprocess.run(['sh', '-n', str(ROOT / 'tools/compose.sh')], check=True)


class DoctorTests(TestCase):
    @patch('grader.management.commands.check_autograder.executar_avaliacao', return_value=report(1))
    def test_doctor_dispatches_configured_engine_without_creating_records(self, evaluate):
        with override_settings(**{'AUTOGRADER_ENGINE': 'docker', 'LTI_PASSPORTS': f'{KEY}:{SECRET}'}):
            output = io.StringIO()
            call_command('check_autograder', stdout=output)
        self.assertIn('motor docker operacionais', output.getvalue())
        evaluate.assert_called_once()
        self.assertFalse(Aluno.objects.exists())

    @patch('grader.management.commands.check_autograder.MigrationExecutor')
    @patch('grader.management.commands.check_autograder.executar_avaliacao')
    def test_pending_migrations_fail_before_grading(self, evaluate, executor):
        executor.return_value.migration_plan.return_value = ['pending']
        with override_settings(**{'LTI_PASSPORTS': f'{KEY}:{SECRET}'}), self.assertRaisesMessage(CommandError, 'migrações pendentes'):
            call_command('check_autograder', stdout=io.StringIO())
        evaluate.assert_not_called()
