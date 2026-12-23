"""Envio e recuperação transacional da última nota pelo LTI Basic Outcomes."""
import logging
import uuid
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from django.conf import settings
from django.db import transaction
from django.utils import timezone
import requests
from requests_oauthlib import OAuth1

from .lti import consumer_secret
from .models import Submissao
from .submissions import lti_context

logger = logging.getLogger(__name__)


def _outcomes_xml(sourcedid, score):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<imsx_POXEnvelopeRequest xmlns="http://www.imsglobal.org/services/ltiv1p1/xsd/imsoms_v1p0">'
        '<imsx_POXHeader><imsx_POXRequestHeaderInfo><imsx_version>V1.0</imsx_version>'
        f'<imsx_messageIdentifier>{uuid.uuid4().hex}</imsx_messageIdentifier>'
        '</imsx_POXRequestHeaderInfo></imsx_POXHeader><imsx_POXBody><replaceResultRequest>'
        f'<resultRecord><sourcedGUID><sourcedId>{xml_escape(str(sourcedid))}</sourcedId></sourcedGUID>'
        '<result><resultScore><language>en</language>'
        f'<textString>{score:.4f}</textString>'
        '</resultScore></result></resultRecord></replaceResultRequest></imsx_POXBody>'
        '</imsx_POXEnvelopeRequest>'
    ).encode('utf-8')


def _confirmed(response):
    if response.status_code != 200:
        return False
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError:
        return False
    if root.tag.rsplit('}', 1)[-1] != 'imsx_POXEnvelopeResponse':
        return False
    statuses = root.findall('.//{*}imsx_statusInfo/{*}imsx_codeMajor')
    return len(statuses) == 1 and (statuses[0].text or '').strip() == 'success'


def enviar_nota_ao_edx(lis_outcome_service_url, lis_result_sourcedid, nota_decimal,
                      client_key, client_secret=None):
    if not lis_outcome_service_url or not lis_result_sourcedid:
        return False
    try:
        score = float(nota_decimal)
    except (ValueError, TypeError):
        return False
    if not 0 <= score <= 1:
        return False
    secret = client_secret or consumer_secret(client_key)
    if not secret:
        return False
    try:
        prepared = requests.Request(
            'POST', lis_outcome_service_url, data=_outcomes_xml(lis_result_sourcedid, score),
            headers={'Content-Type': 'application/xml'},
            auth=OAuth1(client_key, secret, signature_method='HMAC-SHA1',
                        force_include_body=True, decoding=None),
        ).prepare()
        if settings.DEBUG and settings.LTI_PASSBACK_DRY_RUN:
            return True
        with requests.Session() as session:
            # PreparedRequest precisa incorporar CA/proxy do ambiente explicitamente.
            environment = session.merge_environment_settings(prepared.url, {}, None, None, None)
            response = session.send(prepared, timeout=15, allow_redirects=False, **environment)
        confirmed = _confirmed(response)
        if settings.LTI_DEBUG:
            logger.info('Callback LTI: HTTP %s, nota=%s, confirmado=%s',
                        response.status_code, score, confirmed)
        return confirmed
    except (requests.RequestException, ValueError):
        logger.exception('Falha HTTP no retorno de nota LTI.')
        return False


def passback(params, submission):
    url, sourcedid = params.get('lis_outcome_service_url'), params.get('lis_result_sourcedid')
    if not url or not sourcedid:
        return None
    # O lock impede que callbacks lentos sobrescrevam uma tentativa mais recente.
    with transaction.atomic():
        current = Submissao.objects.select_for_update().get(pk=submission.pk)
        score = current.nota / 10.0
        current.lti_context = lti_context(params)
        current.passback_attempted_at = timezone.now()
        try:
            success = enviar_nota_ao_edx(url, sourcedid, score, params.get('oauth_consumer_key'))
        except Exception:
            logger.exception('Falha inesperada no retorno de nota LTI.')
            success = False
        current.passback_success = success
        if success:
            current.passback_score = score
        current.save(update_fields=[
            'lti_context', 'passback_attempted_at', 'passback_success', 'passback_score',
        ])
    return success
