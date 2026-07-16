"""Write plate_batch_factory_fields.html as valid UTF-8."""
from pathlib import Path
import re

TARGET = Path(__file__).resolve().parents[1] / 'templates/merchant/partials/plate_batch_factory_fields.html'

doc = r"""<div class="mb-3">
    <label class="form-label small fw-semibold">\u505a\u7248\u5de5\u5382 <span class="text-danger">*</span></label>
    <select name="factory_id" class="form-select form-select-sm"{% if not optional_factory %} required{% endif %}>
        <option value="">\u2014 \u8bf7\u9009\u62e9\u5de5\u5382 \u2014</option>
        {% for f in factories %}
        <option value="{{ f.id }}" {% if batch.factory_id == f.id %}selected{% endif %}>
            {{ f.name }}{% if f.code %}\uff08{{ f.get_code_display }}\uff09{% endif %}
        </option>
        {% empty %}
        <option value="" disabled>\u6682\u65e0\u53ef\u7528\u5de5\u5382\uff0c\u8bf7\u5148\u5728\u300c\u5de5\u5382\u7ba1\u7406\u300d\u4e2d\u6dfb\u52a0</option>
        {% endfor %}
    </select>
    <div class="form-text">\u652f\u6301\u4e0a\u6d77\u3001\u5357\u901a\u3001\u5e7f\u5dde\u7b49\u5df2\u914d\u7f6e\u5de5\u5382</div>
</div>
<div class="mb-3">
    <label class="form-label small fw-semibold">\u751f\u4ea7\u5468\u671f\uff08\u5c0f\u65f6\uff09</label>
    <input type="number" name="production_cycle" class="form-control form-control-sm" value="24" min="1" required>
</div>
"""


def decode(s):
    return re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)

TARGET.write_text(decode(doc), encoding='utf-8', newline='\n')
print('OK')
