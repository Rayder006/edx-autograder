from django.urls import path, re_path
from . import views

urlpatterns = [
    path('avaliacao/', views.lti_grade_endpoint, name='lti_grade_endpoint'),
    path('avaliacao', views.lti_grade_endpoint, name='lti_grade_endpoint_no_slash'),
    path('test-launcher/', views.test_launcher_view, name='test_launcher_view'),
    re_path(r'^exercises/(?P<exercise_id>[A-Za-z0-9_]+)/?$', views.lti_grade_endpoint,
            name='lti_exercise'),
    # O catálogo resolve aliases em cada launch; exercícios novos não exigem restart.
    re_path(r'^(?P<exercise_alias>[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*)/?$',
            views.lti_grade_endpoint, name='lti_exercise_alias'),
]
