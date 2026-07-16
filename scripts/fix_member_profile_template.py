"""Rewrite member_profile_settings.html as valid UTF-8."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'templates/merchant/member_profile_settings.html'
pricing = (ROOT / 'templates/merchant/member_pricing.html').read_text(encoding='utf-8')

marker = 'fa-solid fa-user-gear'
start = pricing.index(marker)
start = pricing.rfind('<div class="card mb-4">', 0, start)
end = pricing.index('<div class="card mb-4">', start + 10)
card_block = pricing[start:end]

doc = (
    "{% extends 'base.html' %}\n"
    "{% block title %}\u5ba2\u6237\u8981\u6c42{% endblock %}\n"
    "{% block page_title %}\u5ba2\u6237\u8981\u6c42{% endblock %}\n"
    "{% block content %}\n"
    '<div class="card mb-4">\n'
    '    <div class="card-body">\n'
    '        <h5 class="mb-1">{{ profile.real_name|default:profile.user.phone }}</h5>\n'
    '        <div class="text-muted small">{{ profile.company_name|default:"-" }} | {{ profile.user.phone }}</div>\n'
    '    </div>\n'
    '</div>\n\n'
    '<form method="post">\n'
    '    {% csrf_token %}\n'
    f"{card_block.rstrip()}\n"
    '    <div class="d-flex gap-2 mt-2">\n'
    '        <button type="submit" class="btn btn-primary">\u4fdd\u5b58</button>\n'
    '        <a href="{% url \'member_list\' %}" class="btn btn-outline-secondary">\u8fd4\u56de\u5217\u8868</a>\n'
    '    </div>\n'
    '</form>\n'
    '{% endblock %}\n'
)

TARGET.write_text(doc, encoding='utf-8', newline='\n')
TARGET.read_text(encoding='utf-8')
print('OK')
