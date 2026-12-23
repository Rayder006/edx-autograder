import pytest


@pytest.fixture(autouse=True)
def test_environment(settings, monkeypatch):
    # O manifest de produção é verificado por collectstatic na integração.
    settings.STORAGES = {
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    }
    settings.LTI_PASSBACK_DRY_RUN = False
    settings.LTI_BYPASS_SIGNATURE_VERIFICATION = False
    monkeypatch.setenv('OAUTHLIB_INSECURE_TRANSPORT', '1')
