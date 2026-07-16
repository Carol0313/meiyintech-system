from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]

red_box = r"""{# \u7ea2\u6846\u8bc6\u522b\u660e\u7ec6\uff08\u4e0e\u4ea7\u54c1\u660e\u7ec6\u5171\u7528 parse_red_boxes \u6570\u636e\u6e90\uff09 #}
{% if item.parse_red_boxes %}
<table class="table table-sm table-bordered mb-0 red-box-sync-table">
    <thead class="table-light">
        <tr><th>\u6846</th><th>\u957f\u00d7\u5bbd(mm)</th><th>\u6570\u91cf</th></tr>
    </thead>
    <tbody>
        {% for box in item.parse_red_boxes %}
        <tr>
            <td>{{ forloop.counter }}</td>
            <td>{{ box.length_mm|floatformat:1 }}\u00d7{{ box.width_mm|floatformat:1 }}</td>
            <td>{{ box.quantity }}\u5757</td>
        </tr>
        {% endfor %}
    </tbody>
</table>
{% endif %}
"""

def decode(s):
    return re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)

(ROOT / 'templates/partials/order_red_box_table.html').write_text(
    decode(red_box), encoding='utf-8', newline='\n'
)

partial = ROOT / 'templates/partials/order_product_details.html'
text = partial.read_text(encoding='utf-8')
text = text.replace(
    '{% if boxes %}??{% else %}{{ item.quantity }}{% endif %}',
    '{% if boxes %}{{ item.total_box_quantity }} <span class="text-muted small">(??)</span>{% else %}{{ item.quantity }}{% endif %}',
)
partial.write_text(text, encoding='utf-8', newline='\n')
print('OK')
