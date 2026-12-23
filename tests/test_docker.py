from django.test import SimpleTestCase, override_settings
from grader.pytest_runner import avaliar_com_pytest
from unittest.mock import patch


SOLUTION = 'n = int(input())\nprint(f"O dígito das dezenas é {(n // 10) % 10}")\n'



class DockerConfigurationTests(SimpleTestCase):
    def test_sibling_volume_path_translation(self):
        from grader.docker_runtime import host_path
        with override_settings(**{'AUTOGRADER_TMP_DIR': '/tmp/autograder', 'AUTOGRADER_TMP_DIR_HOST': '/srv/autograder'}):
            self.assertEqual(host_path('/tmp/autograder/job/result'), '/srv/autograder/job/result')
            with self.assertRaises(ValueError):
                host_path('/another/path')

    @patch('grader.pytest_runner.docker.from_env')
    @patch('grader.pytest_runner.time.monotonic', side_effect=[0, 31])
    @patch('grader.pytest_runner.subprocess.Popen')
    def test_timeout_removes_container_without_local_reexecution(self, run, clock, from_env):
        container = from_env.return_value.containers.run.return_value
        container.status = 'running'
        with override_settings(**{'AUTOGRADER_ALLOW_LOCAL_FALLBACK': True}):
            report = avaliar_com_pytest(SOLUTION, 'week_2_dezenas')
        self.assertEqual(report['nota'], 0)
        self.assertIn('Tempo limite', report['erro'])
        container.remove.assert_called_once_with(force=True)
        run.assert_not_called()
