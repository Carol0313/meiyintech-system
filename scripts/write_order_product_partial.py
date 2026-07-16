"""Write order_product_details.html partial as valid UTF-8."""
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / 'templates/partials/order_product_details.html'

doc = r"""{# ??????????/?????? #}
{% load common_extras %}
<style>
.order-item-spec-cell .order-spec-file-name {
    font-weight: 500;
    max-width: 220px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.order-item-spec-cell .order-spec-line { line-height: 1.55; }
</style>
<h6 class="fw-medium{% if show_item_count %} d-flex justify-content-between align-items-center{% endif %}">
    \u4ea7\u54c1\u660e\u7ec6
    {% if show_item_count %}<span class="small text-muted fw-normal">\u5171 {{ order.items.count }} \u9879</span>{% endif %}
</h6>
<table class="table table-sm table-bordered order-product-details-table">
    <thead class="table-light">
        <tr>
            <th style="width:60px;">\u9884\u89c8</th>
            <th>\u4ea7\u54c1</th>
            <th>\u6750\u6599</th>
            <th>\u539a\u5ea6</th>
            <th>\u5c3a\u5bf8\u4e0e\u6570\u91cf</th>
            <th>\u6570\u91cf</th>
            <th>\u9762\u79ef</th>
            <th>\u5c0f\u8ba1</th>
            {% if show_file_download %}<th>\u6587\u4ef6</th>{% endif %}
        </tr>
    </thead>
    <tbody>
        {% for item in order.items.all %}
        {% with boxes=item.parse_red_boxes %}
        <tr>
            <td class="text-center p-1">
                {% if item.preview_url %}
                <img src="{{ item.preview_url }}" style="width:48px;height:48px;object-fit:contain;border-radius:4px;background:#fff;border:1px solid #eee;" alt="\u9884\u89c8">
                {% else %}
                <div style="width:48px;height:48px;background:#f0f0f0;border-radius:4px;display:flex;align-items:center;justify-content:center;color:#bbb;"><i class="fa-solid fa-file"></i></div>
                {% endif %}
            </td>
            <td>{{ item.get_product_name_display }}</td>
            <td>{{ item.get_material_display }}</td>
            <td>{{ item.thickness }}mm</td>
            <td class="order-item-spec-cell">
                {% if item.original_file_name %}
                <div class="text-muted small mb-1 order-spec-file-name" title="{{ item.original_file_name }}">{{ item.original_file_name }}</div>
                {% endif %}
                {% if boxes %}
                {% for box in boxes %}
                <div class="small order-spec-line">\u6846{{ forloop.counter }}\uff1a{{ box.length_mm|floatformat:1 }}\u00d7{{ box.width_mm|floatformat:1 }} mm \u00d7 {{ box.quantity }}\u5757</div>
                {% endfor %}
                {% else %}
                <div class="small order-spec-line">{{ item.length_mm|floatformat:1 }}\u00d7{{ item.width_mm|floatformat:1 }} mm \u00d7 {{ item.quantity }}\u5757</div>
                {% endif %}
            </td>
            <td>{% if boxes %}{{ item.total_box_quantity }} <span class="text-muted small">(\u5408\u8ba1)</span>{% else %}{{ item.quantity }}{% endif %}</td>
            <td>{{ item.area }}cm\u00b2</td>
            <td>\u00a5{{ item.subtotal }}</td>
            {% if show_file_download %}
            <td>
                {% if item.file %}
                <a href="{% url 'download_order_file' order.id item.id %}" class="small">\u4e0b\u8f7d</a>
                {% else %}<span class="text-muted">\u65e0</span>{% endif %}
            </td>
            {% endif %}
        </tr>
        {% if item.scale_ratio != 100 %}
        <tr class="table-light">
            <td colspan="{% if show_file_download %}9{% else %}8{% endif %}" class="py-1">
                <small class="text-muted"><i class="fa-solid fa-compress text-warning"></i> <strong>\u7f29\u653e\u6bd4\u4f8b\uff1a</strong>{{ item.scale_ratio }}%</small>
            </td>
        </tr>
        {% endif %}
        {% if item.depth %}
        <tr class="table-light">
            <td colspan="{% if show_file_download %}9{% else %}8{% endif %}" class="py-1">
                <small class="text-muted"><i class="fa-solid fa-ruler-vertical text-info"></i> <strong>\u6df1\u5ea6\u8981\u6c42\uff1a</strong>{{ item.depth }}</small>
            </td>
        </tr>
        {% endif %}
        {% if item.special_requests %}
        <tr class="table-light">
            <td colspan="{% if show_file_download %}9{% else %}8{% endif %}" class="py-1">
                <small class="text-muted"><i class="fa-solid fa-comment-dots text-primary"></i> <strong>\u7279\u6b8a\u8981\u6c42\uff1a</strong>{{ item.special_requests }}</small>
            </td>
        </tr>
        {% endif %}
        {% endwith %}
        {% endfor %}
    </tbody>
</table>
<div class="text-end fw-medium fs-5">\u8ba2\u5355\u603b\u91d1\u989d\uff1a\u00a5{{ order.total_amount }}</div>
{% if order.special_requests %}
<div class="mt-3"><strong>\u8ba2\u5355\u7279\u6b8a\u8981\u6c42\uff1a</strong>{{ order.special_requests }}</div>
{% endif %}
"""

# Decode \u escapes in the template source (keep Django tags literal)
import re
def decode_unicode(s):
    return re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)

TARGET.write_text(decode_unicode(doc), encoding='utf-8', newline='\n')
TARGET.read_text(encoding='utf-8')
print('OK')
