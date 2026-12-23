"""Autenticação do launch e token do formulário LTI 1.1."""
import base64
from datetime import datetime, timezone as datetime_timezone
import hashlib
import hmac
import json
import logging
import time
import urllib.parse

from django.conf import settings
from django.core import signing
from django.utils import timezone
from oauthlib.oauth1.rfc5849.signature import base_string_uri

from .models import LTILaunchNonce

logger = logging.getLogger(__name__)


def obter_lti_passports():
    raw = settings.LTI_PASSPORTS
    if isinstance(raw, dict):
        parsed = raw
    else:
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed = None
    if isinstance(parsed, dict):
        return {k.strip(): v.strip() for k, v in parsed.items()
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()}
    passports = {}
    for part in str(raw or '').split(','):
        fields = part.strip().split(':')
        if len(fields) == 2:
            key, secret = fields
        elif len(fields) >= 3:
            key, secret = fields[1], ':'.join(fields[2:])
        else:
            continue
        if key.strip() and secret.strip():
            passports[key.strip()] = secret.strip()
    return passports


def consumer_secret(key):
    secret = obter_lti_passports().get(key)
    if secret:
        return secret
    return settings.LTI_SHARED_SECRET if key and key == settings.LTI_CONSUMER_KEY else None


def escape(text):
    return urllib.parse.quote(str(text), safe='~')


def _expected_signature(request, secret):
    params = [(escape(key), escape(value)) for query in (request.GET, request.POST)
              for key, values in query.lists() if key != 'oauth_signature' for value in values]
    normalized = '&'.join(f'{key}={value}' for key, value in sorted(params))
    base = '&'.join([request.method.upper(), escape(base_string_uri(request.build_absolute_uri())),
                     escape(normalized)])
    return base64.b64encode(hmac.new((escape(secret) + '&').encode(), base.encode(), hashlib.sha1).digest()).decode()


def _remember_nonce(key, nonce, timestamp):
    tolerance = settings.LTI_NONCE_MAX_AGE
    if not nonce or len(nonce) > 1024 or abs(time.time() - timestamp) > tolerance:
        return False
    digest = hashlib.sha256(json.dumps([key, nonce]).encode()).hexdigest()
    LTILaunchNonce.objects.filter(expires_at__lte=timezone.now()).delete()
    _, created = LTILaunchNonce.objects.get_or_create(
        digest=digest,
        defaults={'expires_at': datetime.fromtimestamp(timestamp + tolerance, datetime_timezone.utc)},
    )
    return created


def valid_launch(request):
    if settings.DEBUG and settings.LTI_BYPASS_SIGNATURE_VERIFICATION:
        return True
    key = request.POST.get('oauth_consumer_key')
    secret = consumer_secret(key)
    if not secret or request.POST.get('oauth_signature_method') != 'HMAC-SHA1':
        return False
    expected = _expected_signature(request, secret)
    valid = hmac.compare_digest(expected.encode(), request.POST.get('oauth_signature', '').encode())
    if settings.LTI_DEBUG:
        logger.info('Launch LTI: path=%s assinatura=%s', request.path, valid)
    if not valid:
        return False
    try:
        timestamp = int(request.POST.get('oauth_timestamp', ''))
    except (TypeError, ValueError):
        return False
    return _remember_nonce(key, request.POST.get('oauth_nonce', ''), timestamp)


def launch_context(request, exercise_id):
    params = {key: request.POST.get(key) for key in (
        'lis_result_sourcedid', 'lis_outcome_service_url', 'oauth_consumer_key',
        'context_id', 'resource_link_id',
    )}
    params['custom_exercise_id'] = (exercise_id or request.GET.get('exercise')
                                  or request.POST.get('custom_exercise_id') or request.POST.get('resource_link_id'))
    params['user_id'] = request.POST.get('user_id') or request.POST.get('lis_result_sourcedid')
    return params


def form_context(token):
    params = signing.loads(token, max_age=settings.LTI_TOKEN_MAX_AGE)
    if not isinstance(params, dict):
        raise signing.BadSignature('Sessão LTI inválida.')
    return params
