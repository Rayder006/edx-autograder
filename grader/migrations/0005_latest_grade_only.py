from django.db import migrations
from django.db.models import F


def mark_outdated_passbacks(apps, schema_editor):
    Submission = apps.get_model('grader', 'Submissao')
    Submission.objects.using(schema_editor.connection.alias).filter(
        passback_success=True,
    ).exclude(passback_score=F('nota') / 10.0).update(passback_success=None)


class Migration(migrations.Migration):
    dependencies = [('grader', '0004_lti_context_and_delivery')]
    operations = [
        migrations.RunPython(mark_outdated_passbacks, migrations.RunPython.noop),
        migrations.RemoveIndex(model_name='submissao', name='grader_subm_exercis_7660e4_idx'),
        migrations.RemoveField(model_name='submissao', name='maior_nota'),
    ]
