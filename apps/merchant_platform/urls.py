from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from . import views
from . import views_smart_nest as sn

_sn = views.merchant_required  # 商家后台权限（含登录/审核/商家状态校验）

urlpatterns = [
    path('', views.merchant_dashboard, name='merchant_dashboard'),
    path('tools/layout/', views.merchant_layout_tool, name='merchant_layout_tool'),
    # 智能拼版在线版 API（login_required 由 merchant_required 内部覆盖）
    # 前端通过 fetch 提交，文件较大且站点使用自定义 csrf_failure 视图；
    # csrf_exempt 必须包在最外层（merchant_required 的 wrapper 无 @wraps，标内层无效）。
    # 权限不因此削弱：merchant_required 仍要求登录+商家审核；session cookie SameSite=Lax 已阻挡跨站携带。
    path('tools/layout/api/upload/', csrf_exempt(_sn(sn.api_sn_upload)), name='sn_api_upload'),
    path('tools/layout/api/job/<str:job_id>/', csrf_exempt(_sn(sn.api_sn_job)), name='sn_api_job'),
    path('tools/layout/api/nest/', csrf_exempt(_sn(sn.api_sn_nest)), name='sn_api_nest'),
    path('tools/layout/api/export/', csrf_exempt(_sn(sn.api_sn_export)), name='sn_api_export'),
    path('tools/layout/api/download/', csrf_exempt(_sn(sn.api_sn_download)), name='sn_api_download'),
    path('analytics/', views.merchant_analytics, name='merchant_analytics'),
    path('settings/', views.merchant_settings, name='merchant_settings'),
    # 客户管理
    path('members/', views.member_list, name='member_list'),
    path('members/<int:profile_id>/pricing/', views.member_pricing, name='member_pricing'),
    path('members/<int:profile_id>/profile/', views.member_profile_settings, name='member_profile_settings'),
    path('members/<int:profile_id>/approve/', views.member_approve, name='member_approve'),
    path('members/<int:profile_id>/reject/', views.member_reject, name='member_reject'),
    path('members/<int:profile_id>/adjust-credit/', views.member_adjust_credit, name='member_adjust_credit'),
    # 工厂管理（生产工作台）
    path('factories/', views.factory_list, name='factory_list'),
    path('factories/add/', views.factory_add, name='factory_add'),
    path('factories/<uuid:pk>/edit/', views.factory_edit, name='factory_edit'),
    path('factories/<uuid:pk>/delete/', views.factory_delete, name='factory_delete'),
    path('factories/<uuid:pk>/settings/', views.factory_settings, name='factory_settings'),
    path('factories/<uuid:pk>/', views.factory_detail, name='factory_detail'),
    path('factories/<uuid:pk>/export-inventory/', views.export_inventory, name='export_inventory'),
    # 商品规格
    path('specs/', views.spec_list, name='spec_list'),
    path('specs/toggle/', views.spec_toggle, name='spec_toggle'),
    path('specs/custom-request/', views.spec_custom_request, name='spec_custom_request'),
    # 订单管理
    path('orders/', views.merchant_orders, name='merchant_orders'),
    path('orders/export/', views.merchant_orders_export, name='merchant_orders_export'),
    path('orders/batch-process/', views.batch_process_orders, name='batch_process_orders'),
    path('orders/batch-download-files/', views.batch_download_order_files, name='batch_download_order_files'),
    path('orders/batch-download-files/<uuid:record_id>/', views.batch_download_order_files_again, name='batch_download_order_files_again'),
    path('orders/<uuid:order_id>/delete/', views.merchant_delete_order, name='merchant_delete_order'),
    path('orders/<uuid:order_id>/', views.merchant_order_detail, name='merchant_order_detail'),
    path('orders/<uuid:order_id>/tracking/', views.api_merchant_tracking_query, name='merchant_api_tracking_query'),
    path('orders/<uuid:order_id>/upload-photo/', views.upload_production_photo, name='upload_production_photo'),
    path('orders/<uuid:order_id>/remake/', views.remake_order_create, name='remake_order_create'),
    path('orders/<uuid:order_id>/download-files/', views.download_order_files, name='download_order_files'),
    path('orders/<uuid:order_id>/items/<uuid:item_id>/download/', views.download_order_file, name='download_order_file'),
    path('orders/<uuid:order_id>/items/<uuid:item_id>/red-box/<int:index>/', views.serve_red_box_preview, name='serve_red_box_preview'),
    # 制版文件上传（阶段1新增）
    path('pending-plate-orders/', views.pending_plate_orders, name='pending_plate_orders'),
    path('upload-plate-file/', views.upload_plate_file, name='upload_plate_file'),
    path('batch-upload-plate-files/', views.batch_upload_plate_files, name='batch_upload_plate_files'),
    path('orders/<uuid:order_id>/items/<uuid:item_id>/download-plate/', views.download_plate_file, name='download_plate_file'),
    # 成品照片（制版文件页按行上传，2026-08-07 新增）
    path('plate-item-photos/upload/', views.upload_plate_item_photo, name='upload_plate_item_photo'),
    path('plate-item-photos/<uuid:photo_id>/delete/', views.delete_plate_item_photo, name='delete_plate_item_photo'),
    # 制版文件解除关联 + 手动分切截图（2026-08-07 第二批）
    path('orders/<uuid:order_id>/items/<uuid:item_id>/unlink-plate/', views.unlink_plate_file, name='unlink_plate_file'),
    path('cut-screenshot/upload/', views.upload_cut_screenshot, name='upload_cut_screenshot'),
    # 制版文件页真删订单（仅总管理员，2026-08-07 第三批）
    path('orders/<uuid:order_id>/delete-from-plates/', views.delete_plate_order, name='delete_plate_order'),
    # 拼版选择（阶段2新增）
    path('pending-layout-orders/', views.pending_layout_orders, name='pending_layout_orders'),
    path('create-plate-batch/', views.create_plate_batch, name='create_plate_batch'),
    path('plate-batches/<uuid:batch_id>/download/<str:field_name>/', views.download_plate_batch_file, name='download_plate_batch_file'),
    # 拼版工具（新版：跨订单拼版批次）
    path('plate-batches/', views.plate_batch_list, name='plate_batch_list'),
    path('plate-batches/generate/', views.plate_batch_generate, name='plate_batch_generate'),
    path('plate-batches/<uuid:batch_id>/', views.plate_batch_detail, name='plate_batch_detail'),
    path('plate-batches/<uuid:batch_id>/confirm/', views.plate_batch_confirm, name='plate_batch_confirm'),
    path('plate-batches/<uuid:batch_id>/reject/', views.plate_batch_reject, name='plate_batch_reject'),
    path('plate-batches/<uuid:batch_id>/update-layout/', views.plate_batch_update_layout, name='plate_batch_update_layout'),
    # 拼版工具（旧版兼容）
    path('plate-layout/', views.plate_layout_orders, name='plate_layout_orders'),
    path('plate-layout/<uuid:order_id>/work/', views.plate_layout_work, name='plate_layout_work'),
    path('production-board/', views.factory_production_board, name='factory_production_board'),
    path('recognize-express-label/', views.recognize_express_label, name='recognize_express_label'),
    # 岗位与子账号
    path('roles/', views.role_list, name='role_list'),
    path('roles/<int:role_id>/edit/', views.role_edit, name='role_edit'),
    path('staff-login-logs/', views.staff_login_logs, name='staff_login_logs'),
    path('subaccounts/', views.subaccount_list, name='subaccount_list'),
    path('subaccounts/add/', views.subaccount_add, name='subaccount_add'),
    path('subaccounts/<int:staff_id>/edit/', views.subaccount_edit, name='subaccount_edit'),
    # 对账单管理
    path('statements/', views.statement_list, name='statement_list'),
    path('statements/generate/', views.statement_generate, name='statement_generate'),
    path('statements/<uuid:statement_id>/', views.statement_detail, name='statement_detail'),
    path('statements/<uuid:statement_id>/mark-paid/', views.statement_mark_paid, name='statement_mark_paid'),
    path('statements/<uuid:statement_id>/settle/', views.statement_settle, name='statement_settle'),
    path('statements/<uuid:statement_id>/export/', views.statement_export, name='statement_export'),
    # 投诉管理
    path('complaints/', views.complaint_list, name='merchant_complaint_list'),
    path('complaints/<uuid:complaint_id>/', views.complaint_detail, name='merchant_complaint_detail'),
]
