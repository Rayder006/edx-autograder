from django.core import signing
from django.test import TestCase, override_settings
from grader.models import Submissao
from unittest.mock import patch


class IframeTests(TestCase):
    def setUp(self):
        self.params = {'user_id': 'interface-user', 'custom_exercise_id': 'week_2_dezenas',
                       'oauth_consumer_key': 'interface-key'}
        self.token = signing.dumps(self.params)

    def submit(self):
        return self.client.post('/lti/avaliacao/', {'lti_token': self.token, 'custom_student_code': 'print(1)'})

    @patch('grader.views.executar_avaliacao', return_value={'sucesso': True, 'nota': 0, 'baterias': [], 'detalhes': []})
    def test_native_form_and_feedback_work_without_javascript_after_a_result(self, evaluate):
        response = self.submit()
        self.assertContains(response, '<summary>Enviar novamente</summary>', html=True)
        self.assertContains(response, 'type="file"')
        self.assertNotContains(response, 'Docker')
        self.assertContains(response, 'name="custom_student_code"')
        self.assertContains(response, 'name="lti_token"')
        self.assertContains(response, 'usp/iframe.css')
        self.assertContains(response, 'usp/iframe.js')
        self.assertEqual(Submissao.objects.get().tentativas, 1)

    @patch('grader.views.executar_avaliacao', return_value={'sucesso': True, 'nota': 1, 'baterias': [], 'detalhes': []})
    def test_operator_can_replace_the_template_without_changing_the_view(self, evaluate):
        templates = [{
            'BACKEND': 'django.template.backends.django.DjangoTemplates',
            'OPTIONS': {'loaders': [('django.template.loaders.locmem.Loader', {
                'custom.html': '<p>USP personalizado: {{ exercise_name }} — {{ nota_10 }}</p>'
                               '<form method="post"><input name="lti_token" value="{{ lti_token }}"></form>',
            })]},
        }]
        with override_settings(TEMPLATES=templates, AUTOGRADER_IFRAME_TEMPLATE='custom.html'):
            self.assertContains(self.submit(), 'USP personalizado:')
        self.assertEqual(Submissao.objects.get().nota, 10)
